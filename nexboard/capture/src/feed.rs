//! Spieldaten für die A2Tools-Plugins, die nicht aus einzelnen Paketen kommen (Daemon:
//! `deckbar_daemon/plugins.py`): der eigene Charakter und die Meldungen, die im Meter dessen
//! Ereignis-Schleife liest (Feldboss-Karte, Abyss, Todesursachen, Würfeln, Schwarzmarkt, Kills/Tode).
//!
//!   stdout  {"type":"plugin_character","data":…}         bei jeder Änderung
//!           {"type":"plugin_feed","event":"bossMap"|"abyss"|"deathRecap"|"lootRoll"|"blackMarket"|"kda"|"loot"|"drop",
//!            "data":…,"at":ms}
//!           {"type":"plugin_feed","event":"dropFeed","data":{"party":bool,"own":true},"at":ms}   einmal beim
//!            Start: dieser Mitschnitt liefert Drops (own: die eigene Beute aus dem Inventar, party: auch die
//!            der Gruppe, nur mit Feature drop-owner)
//!           {"type":"plugin_feed","event":"inventory","data":{"name","serverId","stacks":[…]},"at":ms}
//!            Tasche und persönliches Lager des eigenen Charakters, ganz, bei jeder Änderung (erst nach der
//!            Liste beim Einloggen; für den NexHub)

use std::sync::Arc;

use a2tools_dps_meter_lib::capture::abyss_artifacts::ArtifactState;
use a2tools_dps_meter_lib::capture::boss_map::BossMap;
use a2tools_dps_meter_lib::capture::inventory::{Stack, WAREHOUSE};
use a2tools_dps_meter_lib::capture::loot::{DropSeen, ItemGained, LootEvent, Owner};
use a2tools_dps_meter_lib::combat::data_storage::DataStorage;
use serde::Serialize;
use serde_json::{Value, json};

use crate::out::{Message, Out};

/// Wer spielt, wie ihn Plugins mit `events:character` sehen (wie `character` im Plugin-Host).
fn character(storage: &DataStorage) -> Value {
    let p = storage.local_profile();
    let list = storage.entry_list();
    let theirs = matches!((list.owner.as_deref(), p.name.as_deref()), (Some(o), Some(n)) if o.trim() == n.trim());
    let odyle =
        list.odyle_energy.filter(|_| theirs).map(|(basic, charged)| json!({ "basic": basic, "charged": charged }));
    let content = (theirs && !list.counts.is_empty()).then(|| json!(list.counts));
    let shop = (theirs && !list.shop_limits.is_empty()).then(|| json!(list.shop_limits));
    let crafts = (theirs && !list.crafts.is_empty()).then(|| json!(list.crafts));
    json!({
        "name": p.name,
        "serverId": p.server_id,
        "level": p.level,
        "class": p.class.map(|c| c.class_name().to_string()),
        "combatPower": p.combat_power,
        "gearScore": p.gear_score,
        "odyleEnergy": odyle,
        "contentCounts": content,
        "shopLimits": shop,
        "crafts": crafts,
        "kinahToday": list.kinah_today.filter(|_| theirs),
        "abyssPoints": list.abyss_points.filter(|_| theirs).map(|(p, l)| [p, l]),
        "contentTimes": Some(list.times).filter(|t| theirs && !t.is_empty()),
    })
}

/// Tasche und persönliches Lager des eigenen Charakters, sobald die Liste beim Einloggen kam. Nur wenn die
/// Liste dem gespielten Charakter gehört (wie in `character`), sonst nichts.
fn inventory(storage: &DataStorage) -> Option<Value> {
    let p = storage.local_profile();
    let list = storage.entry_list();
    let name = p.name.as_deref()?.trim();
    if list.owner.as_deref().map(str::trim) != Some(name) {
        return None;
    }
    let stacks = list.inventory?;
    Some(json!({ "name": name, "serverId": p.server_id, "stacks": stacks_json(&stacks) }))
}

/// Je Stapel Gegenstand, Anzahl, Ort (`bag`, `warehouse`) und Ende (unix ms, nur bei Gegenständen, die
/// ablaufen); aufgebrauchte Stapel (Anzahl 0) fallen weg.
fn stacks_json(stacks: &[Stack]) -> Vec<Value> {
    stacks
        .iter()
        .filter(|s| s.count > 0)
        .map(|s| {
            let place = if s.place == WAREHOUSE { "warehouse" } else { "bag" };
            json!({ "item": s.item, "count": s.count, "place": place, "expires": s.expires })
        })
        .collect()
}

fn abyss_event(state: &ArtifactState, seen_ms: i64) -> Value {
    let secs = |ms: i64| (ms > 0).then_some(ms / 1000);
    let wars: Vec<_> = state
        .wars
        .iter()
        .map(|w| json!({ "event": w.event_id, "since": secs(w.since_ms), "until": secs(w.until_ms) }))
        .collect();
    let artifacts: Vec<_> =
        state.artifacts.iter().map(|a| json!({ "id": a.id, "event": a.event_id(), "owner": a.owner.name() })).collect();
    json!({ "observedAt": seen_ms / 1000, "wars": wars, "artifacts": artifacts })
}

fn boss_map_event(map: &BossMap) -> Value {
    let secs = |ms: i64| (ms > 0).then_some(ms / 1000);
    let bosses: serde_json::Map<String, Value> = map
        .bosses
        .iter()
        .map(|b| {
            let entry = json!({
                "state": if b.up { "up" } else { "dead" },
                "upSince": if b.up { secs(b.time_ms) } else { None },
                "nextSpawn": if b.up { None } else { secs(b.time_ms) },
                "reportedAt": map.seen_ms / 1000,
                "confirmed": true,
            });
            (b.id.to_string(), entry)
        })
        .collect();
    json!({ "map": map.map_id, "bosses": bosses })
}

/// Liest, was sich seit dem letzten Aufruf getan hat, und meldet es (Takt: `watch`).
#[derive(Default)]
struct Feed {
    told: Option<Value>,
    inventory_told: Option<Value>,
    map_seq: u64,
    abyss_seq: u64,
    recap_seq: u64,
    roll_seq: u64,
    market_seq: u64,
    kda_seq: u64,
    loot_seq: u64,
    /// Monster des letzten Kills der Gruppe: ihm gehört, was danach ins Inventar kommt
    last_kill: Option<i32>,
}

impl Feed {
    fn poll(&mut self, storage: &DataStorage, out: &Out) {
        let now = character(storage);
        if self.told.as_ref() != Some(&now) {
            out.send(&Message::PluginCharacter { data: &now });
            self.told = Some(now);
        }
        if let Some(items) = inventory(storage).filter(|i| self.inventory_told.as_ref() != Some(i)) {
            out.send(&Message::PluginFeed { event: "inventory", at: now_ms(), data: &items });
            self.inventory_told = Some(items);
        }
        let feed = |event: &str, at: i64, data: Value| out.send(&Message::PluginFeed { event, at, data: &data });
        if let Some((next, maps)) = storage.boss_maps_since(self.map_seq) {
            self.map_seq = next;
            if let Some(map) = maps.iter().filter(|m| m.header == 0).max_by_key(|m| m.seen_ms) {
                feed("bossMap", map.seen_ms, boss_map_event(map));
            }
        }
        if let Some((next, artifacts, seen_ms)) = storage.abyss_artifacts_since(self.abyss_seq) {
            self.abyss_seq = next;
            if !artifacts.artifacts.is_empty() {
                feed("abyss", seen_ms, abyss_event(&artifacts, seen_ms));
            }
        }
        // Nummerierte Ereignisse: jedes einzeln, der Daemon hebt sie für später geöffnete Fenster auf
        if let Some((next, recaps)) = storage.death_recaps_since(self.recap_seq) {
            self.recap_seq = next;
            send_each(out, "deathRecap", &recaps, |r| r.at);
        }
        if let Some((next, rolls)) = storage.loot_rolls_since(self.roll_seq) {
            self.roll_seq = next;
            send_each(out, "lootRoll", &rolls, |r| r.at);
        }
        if let Some((next, markets)) = storage.black_markets_since(self.market_seq) {
            self.market_seq = next;
            send_each(out, "blackMarket", &markets, |m| m.at);
        }
        if let Some((next, events)) = storage.kda_since(self.kda_seq) {
            self.kda_seq = next;
            send_each(out, "kda", &events, |e| e.at);
        }
        if let Some((next, events)) = storage.loot_since(self.loot_seq) {
            self.loot_seq = next;
            let profile = storage.local_profile();
            for (event, at, data) in loot_messages(&events, profile.name.as_deref(), &mut self.last_kill) {
                out.send(&Message::PluginFeed { event, at, data: &data });
            }
        }
    }
}

/// Je Beute-Ereignis: `loot` unverändert wie im Meter (Plugins mit `events:loot`), dazu je Gegenstand
/// für die Beuteliste im Hub ein `drop`: die eigenen aus dem Inventar, die der Gruppe aus den Drops.
fn loot_messages(
    events: &[LootEvent],
    you: Option<&str>,
    last_kill: &mut Option<i32>,
) -> Vec<(&'static str, i64, Value)> {
    let mut out = Vec::new();
    for event in events {
        out.push(("loot", event.at(), serde_json::to_value(event).unwrap_or_default()));
        let found: Vec<Value> = match event {
            LootEvent::Kill { mob, by_you, by_party, .. } => {
                if *by_you || *by_party {
                    *last_kill = Some(*mob);
                }
                continue;
            }
            LootEvent::Items { at, items, at_place } => {
                items.iter().filter_map(|i| gained_event(i, *at, at_place.dungeon, *last_kill, you)).collect()
            }
            LootEvent::Drops { at, drops, at_place } => {
                drops.iter().filter_map(|d| drop_event(&Seen::from(d), *at, at_place.dungeon)).collect()
            }
            _ => continue,
        };
        out.extend(found.into_iter().map(|data| ("drop", event.at(), data)));
    }
    out
}

/// Liefert der Mitschnitt auch die Drops der Gruppe? Deren Besitzernamen gibt es nur mit dem
/// A2Tools-Patch (Feature drop-owner, build.sh); ohne ihn nur die eigenen.
const PARTY_DROPS: bool = cfg!(feature = "drop-owner");

/// Ansage beim Start: der Daemon meldet Drops erst als mitgeschrieben, wenn sie kam. `own`: die eigene
/// Beute kommt aus dem Inventar. Ältere Programme sagten das nicht; sie lasen eigene Drops nur aus `1E 56`,
/// und das liefert in Dungeons keine Boss-Beute (sie kommt direkt ins Inventar), also immer eine leere Liste.
fn drop_feed() -> Value {
    json!({ "party": PARTY_DROPS, "own": true })
}

/// Was `drop_event` von einem `DropSeen` braucht; ohne Patch hat er keinen Besitzernamen.
struct Seen<'a> {
    owner: Owner,
    name: Option<&'a str>,
    mob: Option<i32>,
    item: u32,
    count: u32,
}

impl<'a> From<&'a DropSeen> for Seen<'a> {
    fn from(d: &'a DropSeen) -> Self {
        #[cfg(feature = "drop-owner")]
        let name = d.owner_name.as_deref();
        #[cfg(not(feature = "drop-owner"))]
        let name = None;
        Seen { owner: d.owner, name, mob: d.mob, item: d.item, count: d.count }
    }
}

/// Ein gesehener Drop für die Beuteliste: nur Gruppen-Drops mit bekannter Quelle und bekanntem
/// Besitzernamen (ohne Patch fehlt der Name). Eigene zählen aus dem Inventar (`gained_event`), sonst doppelt.
fn drop_event(d: &Seen, at: i64, dungeon: i32) -> Option<Value> {
    if d.owner != Owner::Party {
        return None;
    }
    Some(drop_json(at, dungeon, d.mob?, d.item, d.count.into(), d.name?))
}

/// Ein Gegenstand, der ins eigene Inventar kam, für die Beuteliste: dem Monster des letzten Kills der
/// Gruppe zugeschrieben. Ob das ein Boss war und die Zeit passt, entscheidet der Hub; Beute nach Trash
/// fällt dort weg. Ohne bekannten Zuwachs (ein Stapel zum ersten Mal gesehen) oder ohne Namen: nichts.
fn gained_event(item: &ItemGained, at: i64, dungeon: i32, mob: Option<i32>, you: Option<&str>) -> Option<Value> {
    let count = item.gained.filter(|&n| n > 0)?;
    Some(drop_json(at, dungeon, mob?, item.item, count, you?))
}

fn drop_json(at: i64, dungeon: i32, mob: i32, item: u32, count: u64, owner: &str) -> Value {
    json!({ "tMs": at, "dungeon": dungeon, "mob": mob, "itemId": item, "count": count, "owner": owner })
}

fn send_each<T: Serialize>(out: &Out, event: &str, items: &[T], at: impl Fn(&T) -> i64) {
    for item in items {
        let data = serde_json::to_value(item).unwrap_or_default();
        out.send(&Message::PluginFeed { event, at: at(item), data: &data });
    }
}

fn now_ms() -> i64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis() as i64).unwrap_or_default()
}

/// So oft wie im Meter dessen Ereignis-Schleife liest
const POLL_EVERY: std::time::Duration = std::time::Duration::from_millis(250);

/// Alle POLL_EVERY: dieselben Daten, die im Meter dessen Ereignis-Schleife liest.
pub async fn watch(storage: Arc<DataStorage>, out: Out) {
    let mut feed = Feed::default();
    out.send(&Message::PluginFeed { event: "dropFeed", at: now_ms(), data: &drop_feed() });
    let mut interval = tokio::time::interval(POLL_EVERY);
    interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    loop {
        interval.tick().await;
        feed.poll(&storage, &out);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn inventar_mit_ort_und_ohne_leere_stapel() {
        let stack = |item, count, place, expires| Stack { instance: item, item, count, place, expires };
        let rows = stacks_json(&[
            stack(503700031, 173, 0x01, Some(1_797_379_200_000)),
            stack(100000001, 2, WAREHOUSE, None),
            stack(100000002, 0, 0x01, None),
        ]);
        assert_eq!(
            rows,
            vec![
                json!({ "item": 503700031, "count": 173, "place": "bag", "expires": 1_797_379_200_000i64 }),
                json!({ "item": 100000001, "count": 2, "place": "warehouse", "expires": null }),
            ]
        );
    }

    fn seen(owner: Owner, name: Option<&str>, mob: Option<i32>) -> Seen<'_> {
        Seen { owner, name, mob, item: 100, count: 2 }
    }

    #[test]
    fn drop_event_nimmt_nur_die_gruppe() {
        // eigene Drops zählen aus dem Inventar, fremde nie
        assert!(drop_event(&seen(Owner::Other, Some("X"), Some(5)), 1000, 7).is_none());
        assert!(drop_event(&seen(Owner::You, Some("Ich"), Some(5)), 1000, 7).is_none());
        let v = drop_event(&seen(Owner::Party, Some("Morgan"), Some(5)), 1000, 7).unwrap();
        assert_eq!(v, json!({ "tMs": 1000, "dungeon": 7, "mob": 5, "itemId": 100, "count": 2, "owner": "Morgan" }));
    }

    #[test]
    fn drop_event_ohne_quelle_oder_namen_faellt_weg() {
        assert!(drop_event(&seen(Owner::Party, Some("Morgan"), None), 1, 0).is_none());
        // so sieht es ohne Patch aus: kein Name, Gruppen-Drops fallen weg
        assert!(drop_event(&seen(Owner::Party, None, Some(5)), 1, 0).is_none());
    }

    fn gained(item: u32, gained: Option<u64>) -> ItemGained {
        use a2tools_dps_meter_lib::capture::loot::Change;
        ItemGained { item, total: 9, change: Change::Changed, gained }
    }

    #[test]
    fn inventar_zugang_gehoert_dem_letzten_kill() {
        let v = gained_event(&gained(110460038, Some(1)), 50, 7, Some(5), Some("Navonex")).unwrap();
        assert_eq!(
            v,
            json!({ "tMs": 50, "dungeon": 7, "mob": 5, "itemId": 110460038, "count": 1, "owner": "Navonex" })
        );
        assert!(gained_event(&gained(1, Some(0)), 50, 7, Some(5), Some("Navonex")).is_none()); // verbraucht
        assert!(gained_event(&gained(1, None), 50, 7, Some(5), Some("Navonex")).is_none()); // Zuwachs unbekannt
        assert!(gained_event(&gained(1, Some(1)), 50, 7, None, Some("Navonex")).is_none()); // noch kein Kill
        assert!(gained_event(&gained(1, Some(1)), 50, 7, Some(5), None).is_none()); // eigener Name unbekannt
    }

    fn dropped(owner: Owner) -> DropSeen {
        DropSeen {
            source: 1,
            mob: Some(5),
            item: 100,
            count: 2,
            owner,
            #[cfg(feature = "drop-owner")]
            owner_name: None,
        }
    }

    #[test]
    fn run_mit_beute_wie_im_dungeon() {
        // Ablauf wie in den Mitschnitten vom 27./28.11.: Boss stirbt, die Beute kommt Sekunden später
        // als Inventar-Zugang; der eigene Drop aus `1E 56` zählt nicht noch einmal
        use a2tools_dps_meter_lib::capture::loot::Whereabouts;
        let at_place = Whereabouts { map: 3, dungeon: 7, ..Default::default() };
        let events = [
            LootEvent::Kill { at: 5, entity: 3, mob: 9, by_you: false, by_party: false, at_place }, // Fremde
            LootEvent::Kill { at: 10, entity: 4, mob: 5, by_you: true, by_party: false, at_place },
            LootEvent::Drops { at: 11, drops: vec![dropped(Owner::You), dropped(Owner::Other)], at_place },
            LootEvent::Kill { at: 12, entity: 6, mob: 9, by_you: false, by_party: false, at_place },
            LootEvent::Items { at: 40, items: vec![gained(110460038, Some(1)), gained(2, Some(0))], at_place },
        ];
        let mut last_kill = None;
        let msgs = loot_messages(&events, Some("Navonex"), &mut last_kill);
        let kinds: Vec<_> = msgs.iter().map(|(e, at, _)| (*e, *at)).collect();
        assert_eq!(kinds, [("loot", 5), ("loot", 10), ("loot", 11), ("loot", 12), ("loot", 40), ("drop", 40)]);
        assert_eq!(msgs[1].2["kind"], "kill");
        assert_eq!(msgs[1].2["atPlace"]["dungeon"], 7);
        assert_eq!(msgs[2].2["drops"].as_array().unwrap().len(), 2);
        assert_eq!(
            msgs[5].2,
            json!({ "tMs": 40, "dungeon": 7, "mob": 5, "itemId": 110460038, "count": 1, "owner": "Navonex" })
        );
        assert_eq!(last_kill, Some(5)); // bleibt für den nächsten Abruf
    }

    #[test]
    fn ansage_nennt_eigene_beute_und_gruppen_drops_nur_mit_patch() {
        assert_eq!(drop_feed(), json!({ "party": cfg!(feature = "drop-owner"), "own": true }));
    }

    #[cfg(feature = "drop-owner")]
    #[test]
    fn besitzername_kommt_aus_dem_patch() {
        let d = DropSeen {
            source: 1,
            mob: Some(5),
            item: 100,
            count: 2,
            owner: Owner::Party,
            owner_name: Some("Morgan".into()),
        };
        assert_eq!(drop_event(&Seen::from(&d), 1, 0).unwrap()["owner"], "Morgan");
    }

    #[cfg(not(feature = "drop-owner"))]
    #[test]
    fn ohne_feature_kein_gruppen_drop() {
        assert!(!PARTY_DROPS);
    }

    #[test]
    fn charakter_ist_ohne_daten_leer_aber_vollstaendig() {
        let storage = DataStorage::new();
        let c = character(&storage);
        assert!(c["name"].is_null() && c["odyleEnergy"].is_null());
        assert!(c.get("contentTimes").is_some());
    }
}

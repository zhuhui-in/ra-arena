use std::path::Path;

use anyhow::{Result, anyhow, ensure};
use serde::Serialize;
use vera20k_core::{
    assets::asset_manager::{AssetManager, MediaArchiveMode},
    rules::retail_sources::select_ini,
    headless_scenario::{HeadlessScenario, load_session},
    sim::{house_state::HouseDifficulty, intern::InternedId, world::Simulation},
    skirmish_launch::{
        AiDifficulty, BATTLE_MODE_ID, LaunchCountry, LaunchHumanRole, LaunchStartPosition, LaunchTeam,
        SkirmishAiSlot, SkirmishHumanSlot, SkirmishLaunchMode, SkirmishLaunchSession, SkirmishLocalSlot,
    },
};

use crate::config::{MatchConfig, SeatConfig};

pub fn seat_ai_difficulty(seat: &SeatConfig) -> AiDifficulty {
    match seat.difficulty.as_deref() {
        Some("easy") => AiDifficulty::Easy,
        Some("normal" | "medium") => AiDifficulty::Normal,
        #[cfg(vera_adaptive)]
        Some("vera") => AiDifficulty::Vera,
        _ => AiDifficulty::Hard,
    }
}

pub fn seat_house_difficulty(seat: &SeatConfig) -> HouseDifficulty {
    match seat.difficulty.as_deref() {
        Some("easy") => HouseDifficulty::Easy,
        Some("normal" | "medium") => HouseDifficulty::Normal,
        _ => HouseDifficulty::Hard,
    }
}

pub type Cell = (u16, u16);

pub struct Match {
    pub scene: HeadlessScenario,
    pub launch: SkirmishLaunchSession,
    /// One house per configured seat, in seat order.
    pub owners: Vec<InternedId>,
    pub starts: Vec<Cell>,
    pub layer: Option<ModeLayer>,
}

#[derive(Debug, PartialEq, Eq, Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ModeLayer {
    pub original_row: i32,
    pub override_file: String,
    #[serde(rename = "overrideSha256")]
    pub sha256: String,
    #[serde(rename = "includeSha256")]
    pub includes: Vec<String>,
}

impl ModeLayer {
    pub fn validate(&self, mode: &SkirmishLaunchMode) -> Result<()> {
        ensure!(self.original_row == mode.id && self.override_file == mode.override_file,
            "stockLayer does not belong to requested mode");
        let digest = |s: &String| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit());
        ensure!(digest(&self.sha256) && self.includes.iter().all(digest), "invalid stockLayer digest");
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NativeAiProof {
    pub non_passive_houses: usize,
    pub human: bool,
    pub difficulty: &'static str,
    pub command_driven: bool,
}

/// Every controlled seat is a human house and every native seat a built-in
/// AI of the configured difficulty that no controller drives; no other house plays.
pub fn prove_native_ai(
    sim: &Simulation,
    owners: &[InternedId],
    controlled: usize,
    seats: &[SeatConfig],
) -> Result<NativeAiProof> {
    ensure!(
        controlled < owners.len() && seats.len() == owners.len(),
        "expected at least one built-in AI seat"
    );
    let non_passive_houses = sim
        .houses()
        .iter()
        .filter(|(_, h)| !h.multiplay_passive())
        .count();
    let house = |id: &InternedId| sim.houses().get(id).filter(|h| !h.multiplay_passive());
    let expected: Vec<HouseDifficulty> = seats[controlled..]
        .iter()
        .map(seat_house_difficulty)
        .collect();
    ensure!(
        non_passive_houses == owners.len()
            && owners[..controlled]
                .iter()
                .all(|id| house(id).is_some_and(|h| h.is_human()))
            && owners[controlled..]
                .iter()
                .zip(expected.iter())
                .all(|(id, &diff)| {
                    house(id).is_some_and(|h| {
                        !h.is_human() && h.difficulty() == diff
                    })
                }),
        "expected only built-in AI opponents with configured difficulty after the controlled seats"
    );
    // The engine's numeric handicap for Adaptive is Hard. Verify the actual
    // commander before attesting "vera", even if a map overrides the profile.
    #[cfg(vera_adaptive)]
    for (id, seat) in owners[controlled..].iter().zip(&seats[controlled..]) {
        let h = house(id).unwrap();
        ensure!(seat.difficulty.as_deref() == Some("vera")
            && h.ai_profile() == vera20k_core::rules::vera_ai::AiProfile::Adaptive
            && h.plays_commander(), "adaptive VERA commander not active");
    }
    let first = expected[0];
    let difficulty = if cfg!(vera_adaptive) {
        "vera"
    } else if expected.iter().all(|&d| d == first) {
        match first {
            HouseDifficulty::Easy => "easy",
            HouseDifficulty::Normal => "normal",
            HouseDifficulty::Hard => "hard",
        }
    } else {
        "mixed"
    };
    Ok(NativeAiProof {
        non_passive_houses,
        human: false,
        difficulty,
        command_driven: false,
    })
}

fn team(team: Option<u8>) -> LaunchTeam {
    team.map_or(LaunchTeam::None, LaunchTeam::Team)
}

// Upstream permits a missing mode INI as an empty layer. Explicit
// Arena modes require the named layer before starting a simulation.
fn require_layer(retail: &Path, mode: &SkirmishLaunchMode) -> Result<ModeLayer> {
    let name = &mode.override_file;
    let assets = AssetManager::new(retail, MediaArchiveMode::STOCK_DIGITAL)?
        .with_ini_roots(&Default::default())?;
    let selected = select_ini(&assets, name)
        .map_err(|e| anyhow!("required mode layer {name} unavailable: {e}"))?;
    ensure!(!selected.ini.is_empty(), "empty mode layer {name}");
    Ok(ModeLayer {
        original_row: mode.id,
        override_file: name.clone(),
        sha256: selected.source.source_sha256,
        includes: selected.included_sources.into_iter().map(|i| i.source_sha256).collect(),
    })
}

pub fn mode_info(retail: &Path, row: i32) -> Result<ModeLayer> {
    require_layer(retail, &crate::config::stock_mode(row)?)
}

pub(crate) fn checked_layer(retail: &Path, cfg: &MatchConfig) -> Result<Option<ModeLayer>> {
    let layer = cfg.stock_mode.map(|row| mode_info(retail, row)).transpose()?;
    if let Some(pin) = &cfg.stock_layer {
        ensure!(Some(pin) == layer.as_ref(), "stock mode layer differs from preflight");
    }
    Ok(layer)
}

// Rebuild the same seat bindings and options during replay verification.
pub(crate) fn planned_session(cfg: &MatchConfig) -> Result<SkirmishLaunchSession> {
    let controlled = cfg.controlled_seats();
    let natives = &cfg.seats[controlled..];
    let mode = crate::config::stock_mode(cfg.stock_mode.unwrap_or(BATTLE_MODE_ID))?;
    let humans = cfg.seats[..controlled].iter().enumerate().map(|(i, seat)| SkirmishHumanSlot {
        name: seat.name.clone(),
        raw_slot_index: Some(i as u8),
        role: LaunchHumanRole::from_observer(false),
        slot: SkirmishLocalSlot {
            country: LaunchCountry::ALL[seat.country],
            country_random: false,
            color_index: seat.color,
            color_random: false,
            start_position: LaunchStartPosition::Position(seat.start_waypoint),
            team: team(seat.team),
        },
    }).collect();
    let opponents = natives.iter().enumerate().map(|(i, seat)| SkirmishAiSlot {
        raw_slot_index: (controlled + i) as u8,
        country: LaunchCountry::ALL[seat.country],
        country_random: false,
        color_index: seat.color,
        color_random: false,
        start_position: LaunchStartPosition::Position(seat.start_waypoint),
        team: team(seat.team),
        difficulty: seat_ai_difficulty(seat),
    }).collect();
    let mut launch = SkirmishLaunchSession::from_rows(
        mode, Some(cfg.map.clone()), humans, 0, opponents, Default::default(),
    );
    // Preserve the native baseline's pre-commander team AI and its opening grant.
    launch.previous_vera_slots = launch.opponents.iter().zip(natives)
        .filter(|(_, seat)| seat.difficulty.as_deref() != Some("vera"))
        .map(|(ai, _)| ai.raw_slot_index).collect();
    let options = &mut launch.options;
    options.bases = cfg.full();
    options.unit_count = cfg.units();
    options.starting_credits = cfg.starting_credits;
    options.short_game = cfg.short_game.unwrap_or(cfg.full());
    options.super_weapons = cfg.superweapons;
    options.mcv_redeploy = cfg.full() && cfg.mcv_redeploy.unwrap_or(false);
    options.fog_of_war = cfg.fog_of_war.unwrap_or(false);
    options.shroud = cfg.shroud.unwrap_or(true);
    options.crates = cfg.crates.unwrap_or(false);
    options.ally_change_allowed = false;
    Ok(launch)
}

pub(crate) fn start_cells(
    map: &vera20k_core::map::map_file::MapFile,
    cfg: &MatchConfig,
) -> Result<Vec<Cell>> {
    let starts = cfg
        .seats
        .iter()
        .map(|seat| {
            let waypoint = seat.start_waypoint;
            map.waypoints
                .get(&u32::from(waypoint))
                .map(|wp| (wp.rx, wp.ry))
                .ok_or_else(|| anyhow!("start waypoint {waypoint} is missing from the map"))
        })
        .collect::<Result<Vec<_>>>()?;
    ensure!(
        starts
            .iter()
            .enumerate()
            .all(|(i, cell)| !starts[..i].contains(cell)),
        "start waypoints share a cell"
    );
    Ok(starts)
}

fn spawn_initial_units(
    scene: &mut HeadlessScenario,
    cfg: &MatchConfig,
    owners: &[InternedId],
    starts: &[Cell],
) -> Result<()> {
    if cfg.initial_units.is_empty() {
        return Ok(());
    }
    let runtime = &mut scene.runtime;
    crate::initial_units::apply(
        &mut runtime.simulation,
        &runtime.resources.rules,
        owners,
        starts,
        cfg,
    )
}

/// Rebuild the configured frame-zero objects during replay verification.
pub(crate) fn apply_initial_units(scene: &mut HeadlessScenario, cfg: &MatchConfig) -> Result<()> {
    if cfg.initial_units.is_empty() {
        return Ok(());
    }
    let owners = resolve_owners(scene.sim(), cfg)?;
    let starts = start_cells(&scene.map, cfg)?;
    spawn_initial_units(scene, cfg, &owners, &starts)
}

pub(crate) fn resolve_owners(sim: &Simulation, cfg: &MatchConfig) -> Result<Vec<InternedId>> {
    let controlled = cfg.controlled_seats();
    let owners = cfg
        .seats
        .iter()
        .enumerate()
        .map(|(i, seat)| {
            sim.session()
                .start_slot_houses()
                .get(&u32::from(seat.start_waypoint))
                .copied()
                .filter(|id| {
                    sim.houses()
                        .get(id)
                        .is_some_and(|h| h.is_human() == (i < controlled) && !h.multiplay_passive())
                })
                .ok_or_else(|| {
                    anyhow!("seat {i} start slot did not resolve to the expected house kind")
                })
        })
        .collect::<Result<Vec<_>>>()?;
    let distinct = owners
        .iter()
        .enumerate()
        .all(|(i, id)| !owners[..i].contains(id));
    ensure!(
        distinct
            && sim
                .houses()
                .iter()
                .filter_map(|(id, h)| (!h.multiplay_passive()).then_some(*id))
                .all(|id| owners.contains(&id)),
        "expected one separate non-passive house per seat"
    );
    if cfg.stock_mode.is_some() {
        for (i, &a) in owners.iter().enumerate() {
            for (j, &b) in owners.iter().enumerate() {
                if i == j { continue; }
                let same_team = cfg.seats[i].team.is_some() && cfg.seats[i].team == cfg.seats[j].team;
                ensure!(
                    sim.house_alliances().is_allied(sim.interner(), a, b) == same_team,
                    "loaded alliances differ from requested teams at seats {i}, {j}"
                );
            }
        }
    }
    Ok(owners)
}

// The reviewed CnCNet map code only changes nine starting permissions.
// A matching stock row alone does not establish equivalence after map overrides.
pub(crate) const LAND_RUSH: &str = "ec1b1ce372872974e0e6b40deae23260797f68cfe85a3789962af474b9e3f332";

pub(crate) fn check_land_rush(scene: &HeadlessScenario) -> Result<()> {
    for code in ["DOG", "ADOG", "MTNK", "E1", "GGI", "HTNK", "E2", "INIT", "LTNK"] {
        let allowed = matches!(code, "DOG" | "ADOG");
        ensure!(scene.runtime.resources.rules.object(code)
            .is_some_and(|ty| ty.allowed_to_start_in_multiplayer == allowed),
            "Land Rush setting differs for {code}");
    }
    Ok(())
}

pub fn launch(retail: &Path, cfg: &MatchConfig) -> Result<Match> {
    cfg.validate()?;
    let launch = planned_session(cfg)?;
    let layer = checked_layer(retail, cfg)?;
    let mut scene =
        load_session(retail, &cfg.map, cfg.seed, launch.clone()).map_err(|e| anyhow!("{e}"))?;
    if cfg.land_rush_sha256.is_some() {
        check_land_rush(&scene)?;
    }
    scene.runtime.simulation.arena_reveal_remaining(&scene.runtime.resources.rules);
    scene.runtime.simulation.set_arena_effect_rules(true);
    scene.runtime.simulation.set_arena_no_brute_recycle(true);
    scene.runtime.simulation.set_arena_defense(cfg.defense.is_some());
    let sim = scene.sim();
    if cfg.stock_mode.is_some() {
        ensure!(
            sim.session().multiplayer_mode_class() == Some(launch.mode.class),
            "loaded multiplayer mode does not match the requested row"
        );
    }
    let owners = resolve_owners(sim, cfg)?;
    let starts = start_cells(&scene.map, cfg)?;
    spawn_initial_units(&mut scene, cfg, &owners, &starts)?;
    Ok(Match {
        scene,
        launch,
        owners,
        starts,
        layer,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn crates_are_opt_in_for_legacy_and_explicit_rooms() {
        let mut cfg: MatchConfig = serde_json::from_str(include_str!(
            "../../../../examples/vera-hard-match.json"
        )).unwrap();
        for mode in [None, Some(BATTLE_MODE_ID)] {
            cfg.stock_mode = mode;
            for flag in [None, Some(false), Some(true)] {
                cfg.crates = flag;
                assert_eq!(planned_session(&cfg).unwrap().options.crates, flag == Some(true));
            }
        }
    }

    #[test]
    fn default_session_matches_explicit_battle_and_keeps_native_slot() {
        let mut cfg: MatchConfig = serde_json::from_str(include_str!(
            "../../../../examples/vera-hard-match.json"
        )).unwrap();
        cfg.validate().unwrap();
        let mut adaptive: MatchConfig = serde_json::from_str(include_str!(
            "../../../../examples/vera-hard-match.json"
        )).unwrap();
        adaptive.seats[1].difficulty = Some("vera".into());
        assert_eq!(adaptive.validate().is_ok(), cfg!(vera_adaptive));
        #[cfg(vera_adaptive)]
        {
            let session = planned_session(&adaptive).unwrap();
            assert!(session.previous_vera_slots.is_empty());
            assert_eq!(session.opponents[0].difficulty, AiDifficulty::Vera);
        }
        let legacy = planned_session(&cfg).unwrap();
        assert_eq!(legacy.mode.id, BATTLE_MODE_ID);
        assert_eq!(legacy.previous_vera_slots, [1]);
        assert_eq!(legacy.humans.len(), 1);
        assert_eq!(legacy.opponents[0].raw_slot_index, 1);
        cfg.stock_mode = Some(BATTLE_MODE_ID);
        assert_eq!(planned_session(&cfg).unwrap(), legacy);
        cfg.stock_mode = Some(4);
        assert!(cfg.validate().is_err());
        assert!(planned_session(&cfg).is_err());
    }

    #[test]
    #[ignore = "requires retail YR assets (RA2_DIR)"]
    fn missing_explicit_layer_is_an_error() {
        let dir = crate::config::game_dir(None).unwrap();
        let mut mode = crate::config::stock_mode(BATTLE_MODE_ID).unwrap();
        require_layer(&dir, &mode).unwrap();
        mode.override_file = "RA_ARENA_NONEXISTENT_MODE.ini".into();
        assert!(require_layer(&dir, &mode).is_err());
    }
}

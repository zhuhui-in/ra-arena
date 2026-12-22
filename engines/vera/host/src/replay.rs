use std::{
    fs::File,
    io::{BufWriter, Write},
    num::NonZeroU64,
    path::Path,
};

use anyhow::{Result, anyhow, ensure};
use vera20k_core::sim::replay::{
    REPLAY_VERSION, ReplayHeader, ReplayLaunchInput, ReplayLog, ReplayStartup,
};

use crate::{config::MatchConfig, launch::Match};

fn check_map(cfg: &MatchConfig, startup: &ReplayStartup) -> Result<()> {
    if let Some(expected) = &cfg.map_sha256 {
        ensure!(expected == startup.map_sha256(), "mapSha256 differs from captured map source");
    }
    Ok(())
}

pub fn start(game: &mut Match, cfg: &MatchConfig) -> Result<ReplayLog> {
    let scene = &mut game.scene;
    let sim = &mut scene.runtime.simulation;
    sim.batch_path_searches();
    sim.batch_target_scans();
    sim.present_effect_anims();
    sim.separate_turn_streams(true);
    sim.sleep_idle_objects_in_match();
    sim.hash_state_every(NonZeroU64::MIN);
    let mut log = ReplayLog::new(ReplayHeader {
        version: REPLAY_VERSION,
        tick_hz: cfg.hz().expect("validated tickMs"),
        seed: sim.session().seed(),
        map_name: sim.session().map_name().into(),
        rules_hash: scene.runtime.resources.rules.simulation_config_hash(),
        pixel_conversion_bounds: sim.session().pixel_conversion_bounds(),
    });
    log.arena_engine = Some(ra_arena_live_replay::engine::IDENTITY.into());
    log.startup = Some(Box::new(ReplayStartup::capture(
        &scene.runtime,
        ReplayLaunchInput::Slots(&game.launch),
        &scene.source,
        scene.map.ini.content_hash(),
        cfg.tick_ms,
        Default::default(),
    )?));
    check_map(cfg, log.startup.as_deref().expect("captured Arena startup"))?;
    Ok(log)
}

pub fn write(log: &ReplayLog, path: &Path) -> Result<()> {
    log.standalone_startup()?;
    let mut writer = BufWriter::new(File::create_new(path)?);
    log.write_json(&mut writer)?;
    writer.flush()?;
    Ok(())
}

// Keep the upstream command log readable by the viewer. Only the Arena
// verifier interprets the additional, typed top-level decision.
pub fn write_scenario(
    log: &ReplayLog,
    path: &Path,
    proof: Option<&crate::defense::Proof>,
    land_rush: Option<&str>,
    unverified: bool,
    initial_units: &[crate::config::InitialUnit],
) -> Result<()> {
    #[derive(serde::Serialize)]
    struct Envelope<'a> {
        #[serde(skip_serializing_if = "Option::is_none")]
        arena_defense: Option<&'a crate::defense::Proof>,
        #[serde(skip_serializing_if = "std::ops::Not::not")]
        arena_unverified_objective: bool,
        #[serde(skip_serializing_if = "Option::is_none")]
        arena_land_rush_sha256: Option<&'a str>,
        #[serde(skip_serializing_if = "Option::is_none")]
        arena_initial_units: Option<&'a [crate::config::InitialUnit]>,
        #[serde(flatten)]
        log: &'a ReplayLog,
    }
    log.standalone_startup()?;
    let mut writer = BufWriter::new(File::create_new(path)?);
    serde_json::to_writer(
        &mut writer,
        &Envelope {
            arena_defense: proof,
            arena_unverified_objective: unverified,
            arena_land_rush_sha256: land_rush,
            arena_initial_units: (!initial_units.is_empty()).then_some(initial_units),
            log,
        },
    )?;
    writer.flush()?;
    Ok(())
}

enum Adjudication<'a> {
    Defense(crate::defense::Proof, Option<&'a MatchConfig>),
    Room(&'a MatchConfig),
}

fn verify_seats(
    retail: &Path,
    log: &ReplayLog,
    map: &str,
    policy: Option<Adjudication<'_>>,
    initial_units: &[crate::config::InitialUnit],
    seek: Option<(&MatchConfig, usize, u64)>,
    review_path: Option<&Path>,
    trace_seat: Option<usize>,
    review_frame: Option<u64>,
) -> Result<vera20k_core::sim::replay::ReplayVerification> {
    use vera20k_core::sim::{
        replay::{ReplayPlayback, prepare_authored_replay_world},
        world::FrameEffects,
    };
    let start = log.standalone_startup()?;
    ensure!(start.room_inis.is_none(), "unsupported custom room INIs");
    let launch = start.launch_descriptor(map)?;
    let (teams, starts) = match &policy {
        Some(Adjudication::Defense(proof, _)) => {
            let seats = crate::defense::teams_and_starts(launch.session())?;
            proof.policy.check(start.map_sha256(), log.header.rules_hash, &seats.0)?;
            seats
        }
        None => (vec![], vec![]),
        Some(Adjudication::Room(cfg)) => {
            ensure!(cfg.stock_mode.is_some() || !cfg.initial_units.is_empty()
                || review_path.is_some() || trace_seat.is_some() || review_frame.is_some(),
                "room verification requires an explicit mode");
            (vec![], vec![])
        }
    };
    let mut game = vera20k_core::headless_scenario::load_with_launch_and_ini(
        retail,
        map,
        start.seed(),
        launch,
        &Default::default(),
        start.recorded_game_mode(),
        Some(start.native_id_prefix()?),
        None,
    )
    .map_err(|e| anyhow!("{e}"))?;
    if !initial_units.is_empty() {
        let cfg = match &policy {
            Some(Adjudication::Room(cfg)) => *cfg,
            _ => return Err(anyhow!("replay with initialUnits requires --config")),
        };
        crate::launch::apply_initial_units(&mut game, cfg)?;
    }
    prepare_authored_replay_world(&mut game.runtime.simulation);
    let mut cursor = ReplayPlayback::prepare(
        &mut game.runtime,
        std::sync::Arc::new(log.clone()),
        &game.source,
        game.map.ini.content_hash(),
    )?;
    // Standalone Land Rush replays still have to prove all nine settings.
    // Without a room file there is no frame cap or seat policy to adjudicate.
    let Some(policy) = policy else {
        crate::launch::check_land_rush(&game)?;
        while cursor.can_advance() {
            cursor.advance(&mut game.runtime, &mut FrameEffects::empty())?;
        }
        return cursor.verification(&game.runtime);
    };
    let room = match &policy {
        Adjudication::Room(cfg) => Some(*cfg),
        Adjudication::Defense(_, cfg) => *cfg,
    };
    let owners = if let Some(cfg) = room {
        if cfg.land_rush_sha256.is_some() {
            crate::launch::check_land_rush(&game)?;
        }
        crate::launch::resolve_owners(game.sim(), cfg)?
    } else {
        starts.iter().map(|&wp| {
            game.sim().session().start_slot_houses().get(&u32::from(wp)).copied()
                .ok_or_else(|| anyhow!("missing replay seat"))
        }).collect::<Result<Vec<_>>>()?
    };
    let check_ai = |sim: &vera20k_core::sim::world::Simulation| -> Result<()> {
        if let Some(cfg) = room {
            let controlled = cfg.controlled_seats();
            if controlled < owners.len() {
                crate::launch::prove_native_ai(sim, &owners, controlled, &cfg.seats)?;
            }
        }
        Ok(())
    };
    check_ai(game.sim())?;
    let mut progress = match &policy {
        Adjudication::Defense(proof, _) => crate::stages::Progress::bind(&proof.policy.stages, game.sim())?,
        _ => crate::stages::Progress::default(),
    };
    let mut history = crate::public_rules::RuleHistory::default();
    let mut snapshot = None;
    let mut memory = crate::view::TerrainMemory::new();
    let exploration = room.filter(|cfg| (seek.is_some() || trace_seat.is_some()) && cfg.map_knowledge)
        .map(|_| crate::view::ExplorationMap::capture(game.sim()));
    let mut decision = None;
    let mut pending_tail = false;
    let mut stopped = false;
    let mut review = review_path.map(crate::review::Rows::create).transpose()?;
    let mut events = review_path.map(|p| crate::review::Rows::create(&p.with_extension("events.jsonl"))).transpose()?;
    let mut exact = None;
    let hz = u64::from(log.header.tick_hz);
    let mut sampled = None;
    for entry in &log.ticks {
        let frame = game.sim().session().tick();
        if review_frame == Some(frame) && !entry.arena_score_tail && let Some(cfg) = room {
            exact = Some(crate::review::Rows::sample(game.sim(), &game.runtime.resources.rules,
                &owners, cfg.controlled_seats(), hz));
        }
        if let (Some(out), Some(cfg)) = (&mut review, room)
            && !entry.arena_score_tail && frame.is_multiple_of(10 * hz) && sampled != Some(frame) {
            out.snapshot(game.sim(), &game.runtime.resources.rules, &owners, cfg.controlled_seats(), hz)?;
            sampled = Some(frame);
        }
        ensure!(decision.is_none() && !stopped, "replay continues past match decision");
        ensure!(entry.arena_score_tail == pending_tail, "unexpected or missing Arena score tail");
        if let (Some(cfg), Some(seat)) = (room, trace_seat)
            && !entry.arena_score_tail && frame.is_multiple_of(cfg.interval_frames) && frame < cfg.frame_cap()? {
            let sim = game.sim();
            let owner = owners[seat];
            let checks = crate::actions::Checks { sim, rules: &game.runtime.resources.rules, owner };
            let mut ext = crate::view_extensions(cfg);
            ext.chrono = sim.super_weapons().get(&owner).into_iter().flat_map(|m| m.keys())
                .find_map(|&id| sim.arena_confirmed_chrono_source(owner,id).map(|cell| (id,cell)));
            let v = crate::project_seat(&checks, 0, ext, cfg.terrain_delta.then_some(&mut memory), exploration.as_ref());
            ensure!(!v.overflow, "trace projection overflow at {frame}");
            let mut out = std::io::stdout().lock();
            writeln!(out, "VR {} {}", frame, v.tsv.len())?;
            out.write_all(v.tsv.as_bytes())?;
        }
        if let Some((cfg, seat, target)) = seek {
            let frame = game.sim().session().tick();
            if snapshot.is_none() && frame.is_multiple_of(cfg.interval_frames) && frame < cfg.frame_cap()?
                && !entry.arena_score_tail {
                let checks = crate::actions::Checks {
                    sim: game.sim(), rules: &game.runtime.resources.rules, owner: owners[seat],
                };
                let ext = crate::view_extensions(cfg);
                let view = if let Some(map) = &exploration {
                    crate::view::observe_map(&checks, 0, ext, None, map)
                } else {
                    crate::view::observe_with(&checks, 0, ext)
                };
                ensure!(!view.overflow, "replay projection overflow");
                history.observe(&checks, &view.orders)?;
                if frame == target {
                    let mut result = history.snapshot(seat, frame);
                    if let Adjudication::Defense(proof, _) = &policy {
                        result["defense"] = proof.policy.public_goals(teams[seat], frame)?;
                    }
                    snapshot = Some(result);
                }
            }
        }
        let recording = events.is_some() && !entry.arena_score_tail;
        let mut advance = || cursor.advance(&mut game.runtime, &mut FrameEffects::empty());
        let next = if recording { crate::review::capture(advance) } else { advance() }?
            .ok_or_else(|| anyhow!("replay stopped before end of log"))?;
        if recording && let Some(out) = &mut events {
            // Events on F transform the pre-command state F into F+1.
            out.deaths(&owners, frame)?;
        }
        stopped = next.tick.terminal_score_finalized || !next.tick.frame_committed;
        match &policy {
            Adjudication::Defense(proof, _) => {
                decision = proof.policy.evaluate(game.sim(), &owners, &teams, &mut progress)?;
            }
            Adjudication::Room(cfg) => {
                // Live play records exactly one score-only row immediately after elimination.
                pending_tail = !cfg.unverified_objective && !stopped
                    && crate::elimination_complete(game.sim(), &owners, cfg);
            }
        }
    }
    ensure!(!pending_tail, "missing Arena score tail after elimination");
    let verified = cursor.verification(&game.runtime)?;
    ensure!(verified.checked_hashes == log.ticks.len(), "missing frame hashes");
    check_ai(game.sim())?;
    if let (Some(out), Some(cfg)) = (&mut review, room) {
        if sampled != Some(game.sim().session().tick()) {
            out.snapshot(game.sim(), &game.runtime.resources.rules, &owners, cfg.controlled_seats(), hz)?;
        }
        out.flush()?;
    }
    if let Some(out) = &mut events { out.flush()?; }
    if review_frame == Some(game.sim().session().tick()) && let Some(cfg) = room {
        exact = Some(crate::review::Rows::sample(game.sim(), &game.runtime.resources.rules,
            &owners, cfg.controlled_seats(), hz));
    }
    match policy {
        Adjudication::Defense(proof, _) => {
            ensure!(
                decision.as_ref() == Some(&proof.decision),
                "defense result does not match playback"
            );
            println!(
                "verified defense {}",
                serde_json::to_string(&proof.decision)?
            );
        }
        Adjudication::Room(cfg) if cfg.unverified_objective => {
            let cap = cfg.frame_cap()?;
            ensure!(verified.final_tick <= cap && (stopped || verified.final_tick == cap),
                "incomplete experimental match");
        }
        Adjudication::Room(cfg) => {
            let cap = cfg.frame_cap()?;
            let ended = verified.terminal_score_snapshot.is_some();
            ensure!(
                verified.final_tick <= cap
                    && (ended
                        || (verified.final_tick == cap
                            && !crate::elimination_complete(game.sim(), &owners, cfg))),
                "incomplete stock match"
            );
            let winners = if ended {
                crate::winners(game.sim(), &owners, cfg)
            } else {
                vec![]
            };
            let result = serde_json::json!({
                "status": if ended { "finished" } else { "timeout" },
                "winners": winners.into_iter().map(crate::seat_label).collect::<Vec<_>>(),
                "mapSha256": start.map_sha256(), "rulesHash": format!("{:016x}", log.header.rules_hash)
            });
            println!("verified stock {result}");
        }
    }
    if seek.is_some() {
        println!("verified rules {}", snapshot.ok_or_else(|| anyhow!("no decision at requested frame"))?);
    }
    if review_frame.is_some() {
        println!("SNAPSHOT {}", exact.ok_or_else(|| anyhow!("no snapshot at requested frame"))?);
    }
    Ok(verified)
}

pub fn verify(retail: &Path, path: &Path, expected_config: Option<&Path>, rules_at: Option<(usize, u64)>) -> Result<()> {
    verify_with_review(retail, path, expected_config, rules_at, None)
}

pub fn verify_with_review(retail: &Path, path: &Path, expected_config: Option<&Path>,
    rules_at: Option<(usize, u64)>, review_path: Option<&Path>) -> Result<()> {
    verify_projected(retail, path, expected_config, rules_at, review_path, None, None)
}

pub fn verify_projected(retail: &Path, path: &Path, expected_config: Option<&Path>,
    rules_at: Option<(usize, u64)>, review_path: Option<&Path>, trace_seat: Option<usize>,
    review_frame: Option<u64>) -> Result<()> {
    ensure!(review_frame.is_none() || expected_config.is_some(), "review frame requires --config");
    ensure!(review_path.is_none() || expected_config.is_some(), "review requires --config");
    #[derive(serde::Deserialize)]
    struct Metadata {
        arena_defense: Option<crate::defense::Proof>,
        arena_land_rush_sha256: Option<String>,
        #[serde(default)]
        arena_unverified_objective: bool,
        #[serde(default)]
        arena_initial_units: Vec<crate::config::InitialUnit>,
    }
    use std::io::Read;
    let mut bytes = vec![];
    vera20k_core::sim::replay::replay_reader(path)?.read_to_end(&mut bytes)?;
    let log = ReplayLog::decode_json(&bytes)?;
    let meta: Metadata = serde_json::from_slice(&bytes)?;
    drop(bytes);
    let startup = log.standalone_startup()?;
    ensure!(!meta.arena_unverified_objective || (meta.arena_defense.is_none()
        && !log.ticks.iter().any(|tick| tick.arena_score_tail)),
        "unverified objective cannot have a defense decision or elimination score tail");
    ensure!(!startup.arena_defense() || meta.arena_defense.is_some(),
        "missing Arena defense proof");
    ensure!(meta.arena_initial_units.is_empty() || expected_config.is_some(),
        "replay with initialUnits requires --config");
    ensure!(meta.arena_initial_units.is_empty()
        || (meta.arena_defense.is_none() && meta.arena_land_rush_sha256.is_none()),
        "initialUnits cannot be combined with defense or Land Rush");
    if log.arena_engine.as_deref() == Some(ra_arena_live_replay::engine::IDENTITY) {
        ensure!(startup.arena_defense() == meta.arena_defense.is_some(),
            "defense clock does not match replay policy");
    }
    let map_name = &log.header.map_name;
    // As in the viewer, a loose map beside the replay (or one directory up)
    // is eligible only when it matches the original source bytes.
    let map_beside = if map_name.contains(['/', '\\']) || map_name == "." || map_name == ".." {
        None
    } else {
        path.canonicalize()?
            .ancestors()
            .skip(1)
            .take(2)
            .map(|dir| dir.join(map_name))
            .find(|map| {
                std::fs::read(map).is_ok_and(|bytes| {
                    vera20k_core::util::sha256::sha256_hex(&bytes) == startup.map_sha256()
                })
            })
            .and_then(|map| map.to_str().map(str::to_owned))
    };
    if let Some(pin) = &meta.arena_land_rush_sha256 {
        let descriptor = startup.launch_descriptor(map_beside.as_deref().unwrap_or(map_name))?;
        ensure!(pin == crate::launch::LAND_RUSH && descriptor.session().mode.id == 6
            && !meta.arena_unverified_objective && meta.arena_defense.is_none(),
            "unrecognized Land Rush replay");
    }
    let mut room = None;
    if let Some(config) = expected_config {
        // Do not resolve the original map path. The replay may have moved.
        let expected: MatchConfig =
            serde_json::from_reader(std::io::BufReader::new(File::open(config)?))?;
        expected.validate()?;
        check_map(&expected, startup)?;
        ensure!(expected.land_rush_sha256 == meta.arena_land_rush_sha256,
            "Land Rush declaration differs from replay");
        crate::launch::checked_layer(retail, &expected)?;
        ensure!(expected.unverified_objective == meta.arena_unverified_objective,
            "replay does not match expected objective verification status");
        let descriptor = startup.launch_descriptor(map_beside.as_deref().unwrap_or(map_name))?;
        let session = descriptor.session();
        let planned = crate::launch::planned_session(&expected)?;
        ensure!(
            expected.seed == startup.seed()
                && expected.hz() == Some(log.header.tick_hz)
                // The replay blueprint drops mode menu text and random-map UI flags.
                && planned.mode.id == session.mode.id
                && planned.mode.class == session.mode.class
                && planned.mode.override_file == session.mode.override_file
                && planned.mode.allies_allowed == session.mode.allies_allowed
                && planned.mode.must_ally == session.mode.must_ally
                && planned.options == session.options
                && planned.humans == session.humans
                && planned.opponents == session.opponents
                && planned.ai_player_count == session.ai_player_count
                && planned.local_player_index == session.local_player_index
                && planned.previous_vera_slots == session.previous_vera_slots,
            "replay does not match expected room or seats (options={}, humans={}, AI={})",
            planned.options == session.options, planned.humans == session.humans,
            planned.opponents == session.opponents
        );
        ensure!(
            expected.defense.as_ref() == meta.arena_defense.as_ref().map(|proof| &proof.policy),
            "replay does not match expected defense policy"
        );
        ensure!(
            expected.initial_units == meta.arena_initial_units,
            "replay does not match expected initialUnits"
        );
        room = Some(expected);
    }
    if let Some(i) = trace_seat {
        ensure!(room.as_ref().is_some_and(|cfg| i < cfg.controlled_seats()), "invalid trace seat or missing config");
    }
    let seek = if let Some((seat, target)) = rules_at {
        let cfg = room.as_ref().ok_or_else(|| anyhow!("--rules-at requires --config"))?;
        ensure!(cfg.stock_mode.is_some() && seat < cfg.controlled_seats(), "invalid rule perspective");
        ensure!(target.is_multiple_of(cfg.interval_frames) && target < cfg.frame_cap()?,
            "not a decision frame");
        Some((cfg, seat, target))
    } else { None };
    let result = if let Some(cfg) = room.as_ref().filter(|cfg| cfg.defense.is_none()) {
        verify_seats(
            retail,
            &log,
            map_beside.as_deref().unwrap_or(map_name),
            Some(Adjudication::Room(cfg)),
            &meta.arena_initial_units,
            seek,
            review_path, trace_seat, review_frame,
        )?
    } else if let Some(proof) = meta.arena_defense {
        verify_seats(
            retail,
            &log,
            map_beside.as_deref().unwrap_or(map_name),
            Some(Adjudication::Defense(proof, room.as_ref())),
            &meta.arena_initial_units,
            seek,
            review_path, trace_seat, review_frame,
        )?
    } else if meta.arena_land_rush_sha256.is_some() {
        verify_seats(retail, &log, map_beside.as_deref().unwrap_or(map_name), None, &[],
            None, None, None, None)?
    } else {
        vera20k_core::headless_scenario::verify_replay(retail, &log, map_beside.as_deref())
            .map_err(|e| anyhow!("{e}"))?
    };
    ensure!(
        result.checked_hashes == log.ticks.len(),
        "missing frame hashes"
    );
    if meta.arena_unverified_objective {
        let invalid = serde_json::json!({
            "status":"invalid", "reason":crate::UNVERIFIED, "winners":[],
            "mapSha256":startup.map_sha256(), "rulesHash":format!("{:016x}", log.header.rules_hash)
        });
        println!("verified trial {invalid}");
    }
    println!(
        "verified hashes={} final_tick={} hash={:016x}",
        result.checked_hashes, result.final_tick, result.final_state_hash
    );
    Ok(())
}

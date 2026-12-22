#![forbid(unsafe_code)]

pub mod actions;
pub mod config;
pub mod contacts;
pub mod controllers;
pub mod defense;
pub mod initial_units;
#[path = "../../../../protocol/generated/rust/scenario.rs"]
mod scenario;
pub mod stages;
pub mod launch;
pub mod policy;
pub mod protocol;
mod public_rules;
pub mod replay;
mod review;
pub mod view;

use std::{
    collections::{BTreeMap, HashSet},
    io::{BufRead, Write},
    path::Path,
    time::{Duration, Instant},
};

use anyhow::{Result, ensure};
use serde::Serialize;
use vera20k_core::sim::{
    command::{Command, CommandEnvelope},
    intern::InternedId,
    world::{FrameEffects, Simulation, TickLane},
};

use actions::{Checks, Extensions, MOBILE_LANES, factory};
use config::MatchConfig;
use controllers::Mode;
use launch::NativeAiProof;
use protocol::{Reply, read_reply, write_view};
use vera20k_core::map::source::LoadedMapSource;

fn public_map_name(source: &LoadedMapSource) -> String {
    match source {
        LoadedMapSource::Loose { path, .. } => path
            .file_name()
            .map(|name| name.to_string_lossy().into_owned())
            .unwrap_or_default(),
        LoadedMapSource::Mix { logical_name, .. }
        | LoadedMapSource::Bundled { logical_name, .. } => logical_name.clone(),
        LoadedMapSource::Generated { seed_name, .. } => seed_name.clone(),
        LoadedMapSource::LegacyFallback { label } => label.clone(),
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MatchResult {
    pub status: &'static str,
    /// The lone winning seat; `None` for a draw or a shared team victory.
    pub winner: Option<String>,
    /// Every winning seat (`p1`, `p2`, ...); empty for a draw or timeout.
    pub winners: Vec<String>,
    pub reason: &'static str,
    pub frames: u64,
    pub orders_sent: Vec<u64>,
    pub orders_per_step: Vec<BTreeMap<usize, u64>>,
    pub state_hash: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub effective_mode: Option<serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub decision: Option<defense::Decision>,
    pub rules_hash: String,
    pub map_hash: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub native_ai_proof: Option<NativeAiProof>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub endgame_scores: Vec<review::SeatEndgameScore>,
}

const UNVERIFIED: &str = "Unverified external objective";

pub fn run(
    cfg: &MatchConfig,
    retail: &Path,
    replay_out: &Path,
    modes: &[Mode],
    input: &mut impl BufRead,
    output: &mut impl Write,
) -> Result<MatchResult> {
    run_live(cfg, retail, replay_out, modes, input, output, None, false)
}

pub fn run_live(
    cfg: &MatchConfig,
    retail: &Path,
    replay_out: &Path,
    modes: &[Mode],
    input: &mut impl BufRead,
    output: &mut impl Write,
    live_out: Option<&Path>,
    realtime: bool,
) -> Result<MatchResult> {
    run_live_with_receipts(
        cfg, retail, replay_out, modes, input, output, live_out, realtime, None,
    )
}

pub fn run_live_with_receipts(
    cfg: &MatchConfig,
    retail: &Path,
    replay_out: &Path,
    modes: &[Mode],
    input: &mut impl BufRead,
    output: &mut impl Write,
    live_out: Option<&Path>,
    realtime: bool,
    receipt_seat: Option<usize>,
) -> Result<MatchResult> {
    run_reviewable(cfg, retail, replay_out, modes, input, output, live_out, realtime, receipt_seat, None)
}

pub fn run_reviewable(
    cfg: &MatchConfig,
    retail: &Path,
    replay_out: &Path,
    modes: &[Mode],
    input: &mut impl BufRead,
    output: &mut impl Write,
    live_out: Option<&Path>,
    realtime: bool,
    receipt_seat: Option<usize>,
    review_orders: Option<&Path>,
) -> Result<MatchResult> {
    ensure!(!modes.is_empty(), "specify at least one controller mode");
    ensure!(
        receipt_seat
            .is_none_or(|seat| seat < cfg.controlled_seats() && mode(modes, seat) == Mode::Stdio),
        "order receipts require a controlled stdio seat"
    );
    ensure!(
        live_out != Some(replay_out),
        "live and completed replay outputs must differ"
    );
    ensure!(
        cfg.initial_units.is_empty() || live_out.is_none(),
        "initialUnits requires a headless match without live output"
    );
    let mut live = live_out
        .map(ra_arena_live_replay::Writer::open)
        .transpose()?;
    let result = run_match(
        cfg,
        retail,
        replay_out,
        modes,
        input,
        output,
        live.as_mut(),
        realtime,
        receipt_seat,
        review_orders.map(review::Rows::create).transpose()?,
    );
    if let Err(error) = &result
        && let Some(live) = live.as_mut()
        && let Err(report_error) = live.failure(&format!("{error:#}"))
    {
        eprintln!("could not report live replay failure: {report_error:#}");
    }
    result
}

fn run_match(
    cfg: &MatchConfig,
    retail: &Path,
    replay_out: &Path,
    modes: &[Mode],
    input: &mut impl BufRead,
    output: &mut impl Write,
    mut live: Option<&mut ra_arena_live_replay::Writer>,
    realtime: bool,
    receipt_seat: Option<usize>,
    mut review: Option<review::Rows>,
) -> Result<MatchResult> {
    let mut review_pending = Vec::new();
    let started = Instant::now();
    let profile = std::env::var_os("RA_ARENA_PROFILE").is_some_and(|v| v == "1");
    let mut view_time = Duration::ZERO;
    let mut view_write_time = Duration::ZERO;
    let mut reply_wait_time = Duration::ZERO;
    let mut advance_time = Duration::ZERO;
    let mut record_time = Duration::ZERO;
    let mut live_time = Duration::ZERO;
    let mut views = 0;
    ensure!(
        !replay_out.exists(),
        "replay output already exists: {}",
        replay_out.display()
    );
    let mut game = launch::launch(retail, cfg)?;
    let mut log = replay::start(&mut game, cfg)?;
    let mut decision = None;
    let mut teams = vec![];
    let mut progress = stages::Progress::default();
    if let Some(d) = &cfg.defense {
        ensure!(live.is_none(), "defense requires a headless match");
        teams = defense::teams_and_starts(&game.launch)?.0;
        let start = log.startup.as_ref().expect("captured Arena startup");
        d.check(start.map_sha256(), log.header.rules_hash, &teams)?;
        progress = stages::Progress::bind(&d.stages, game.scene.sim())?;
    }
    let effective_mode = cfg.stock_mode.map(|_| {
        let mode = &game.launch.mode;
        let layer = game.layer.as_ref().expect("explicit stock mode layer");
        let session = game.scene.sim().session();
        let opts = session.game_options();
        let mut effective = serde_json::json!({
            "namespace": "yr", "originalRow": mode.id, "class": mode.class.section(),
            "overrideFile": mode.override_file, "overrideSha256": layer.sha256,
            "includeSha256": layer.includes,
            "startingCredits": opts.starting_credits, "unitCount": opts.unit_count,
            "shortGame": opts.short_game, "bases": opts.bases, "superWeapons": opts.super_weapons,
            "mcvRedeploy": opts.mcv_redeploy, "fogOfWar": opts.fog_of_war, "shroud": opts.shroud,
            "techLevel": opts.tech_level, "allyChangeAllowed": opts.ally_change_allowed,
            "buildOffAlly": opts.build_off_ally, "crates": opts.crates
        });
        if let Some(pin) = &cfg.land_rush_sha256 {
            effective["landRushSha256"] = pin.clone().into();
        }
        effective
    });
    if let Some(mode) = &effective_mode {
        let map = &game.scene.map.header;
        // Internal preflight. Only the typed public projection reaches a bot.
        let start = serde_json::json!({
            "name": public_map_name(&game.scene.source),
            "width": map.width, "height": map.height, "theater": map.theater,
            "mode": mode, "rulesHash": format!("{:016x}", log.header.rules_hash)
        });
        writeln!(output, "MATCH {start}")?;
    }
    let seats = cfg.seats.len();
    let mut published: Vec<_> = (0..seats).map(|_| public_rules::Published::default()).collect();
    let native_ai_proof = (cfg.native_seats() > 0)
        .then(|| {
            launch::prove_native_ai(
                game.scene.sim(),
                &game.owners,
                cfg.controlled_seats(),
                &cfg.seats,
            )
        })
        .transpose()?;
    let controlled = game.owners[..cfg.controlled_seats()].to_vec();
    if let Some(live) = live.as_mut() {
        live.startup(&log)?;
    }
    // Results list every seat; native AI seats send nothing.
    let mut orders_sent = vec![0; seats];
    let mut orders_per_step = vec![BTreeMap::<usize, u64>::new(); seats];
    let mut ack = vec![0; controlled.len()];
    let mut admitted = vec![0; seats];
    let mut delivered = vec![0; controlled.len()];
    let extensions = view_extensions(cfg);
    let exploration = cfg.map_knowledge.then(|| view::ExplorationMap::capture(game.scene.sim()));
    let mut chrono = vec![None; controlled.len()];
    let mut peak_contacts = vec![0; controlled.len()];
    let mut terrain = vec![view::TerrainMemory::new(); controlled.len()];
    let mut history: Vec<[HashSet<u64>; 2]> = vec![Default::default(); controlled.len()];
    let mut commands = Vec::with_capacity(10);
    let mut pending_commits = Vec::with_capacity(seats);
    let mut deliveries = Vec::with_capacity(8);
    let max_frames = cfg.frame_cap()?;
    let sim_started = Instant::now();
    let frames_per_minute = u64::from(log.header.tick_hz) * 60;
    let mut frame_times: Vec<Vec<f64>> = Vec::new();
    let period = Duration::from_secs_f64(1.0 / f64::from(log.header.tick_hz));
    let mut deadline = sim_started + period;
    let ended = loop {
        let sim = game.scene.sim();
        let frame = sim.session().tick();
        if frame >= max_frames {
            break false;
        }
        commands.clear();
        let mut links = actions::paths::Links::default();
        // PlanMgr dispatches a commit before processing edits from the same
        // frame. Queue just one commit per seat in the following frame.
        for owner in pending_commits.drain(..) {
            if let Some(record) = sim.encode_plan_commit_record(owner) {
                commands.push(CommandEnvelope::new(owner, frame + 1, Command::PlanningRecord { record }));
            }
        }
        review_pending.clear();
        deliveries.clear();
        let mut receipt = None;
        if frame.is_multiple_of(cfg.interval_frames) {
            for (seat, &owner) in controlled.iter().enumerate() {
                let view_started = profile.then(Instant::now);
                if chrono[seat].is_some_and(|(id, cell)| {
                    sim.arena_confirmed_chrono_source(owner, id) != Some(cell)
                }) {
                    chrono[seat] = None;
                }
                let ext = Extensions {
                    chrono: chrono[seat],
                    ..extensions
                };
                let checks = Checks {
                    sim,
                    rules: &game.scene.runtime.resources.rules,
                    owner,
                };
                let view = project_seat(&checks, ack[seat], ext,
                    cfg.terrain_delta.then(|| &mut terrain[seat]), exploration.as_ref());
                ensure!(
                    !view.overflow,
                    "seat {seat} terrain or visual observations exceed the view cap"
                );
                peak_contacts[seat] = peak_contacts[seat].max(view.enemies.len());
                history[seat].rotate_right(1);
                history[seat][0].clone_from(&view.contacts);
                if let Some(start) = view_started {
                    views += 1;
                    view_time += start.elapsed();
                }
                let mut strict = None;
                let sent_before = orders_sent[seat];
                let orders = if mode(modes, seat) == Mode::Stdio {
                    let write_started = profile.then(Instant::now);
                    if cfg.stock_mode.is_some() {
                        published[seat].write_new(output, seat, &checks, &view.orders, cfg.rule_chunks)?;
                    }
                    write_view(output, seat, &view.tsv)?;
                    if let Some(start) = write_started {
                        view_write_time += start.elapsed();
                    }
                    let reply_started = profile.then(Instant::now);
                    let reply = read_reply(input, seat)?;
                    if let Some(start) = reply_started {
                        reply_wait_time += start.elapsed();
                    }
                    match reply {
                        Reply::Order { seq, order } if seq > ack[seat] => {
                            ack[seat] = seq;
                            orders_sent[seat] += 1;
                            order.into_iter().collect()
                        }
                        Reply::Batch { seq, orders } if seq > ack[seat] => {
                            let count = orders.len() as u64;
                            ensure!(seq == ack[seat] + count, "invalid batch sequence");
                            ack[seat] = seq;
                            orders_sent[seat] += count;
                            strict = Some(seq);
                            orders
                        }
                        _ => Vec::new(),
                    }
                } else {
                    let order = mode(modes, seat).scripted_order(&view);
                    if order.is_some() {
                        orders_sent[seat] += 1;
                        ack[seat] += 1;
                    }
                    order.into_iter().collect()
                };
                *orders_per_step[seat]
                    .entry((orders_sent[seat] - sent_before) as usize)
                    .or_default() += 1;
                let start = commands.len();
                let mut paths = actions::paths::Batch::default();
                let planned: Vec<_> = orders.iter().filter(|o| o.kind.path()).map(|o| o.subject).collect();
                let mut rejected = !batch_shape_valid(&orders, cfg.max_orders_per_step)
                    || !planned.is_empty() && !sim.planning_selection_has_capacity(owner, &planned);
                let mut positions = (receipt_seat == Some(seat) && !orders.is_empty())
                    .then(|| Vec::with_capacity(orders.len()));
                let review_start = review_pending.len();
                for (batch_index, order) in orders.into_iter().enumerate() {
                    if !rejected
                        && view.offers(&order)
                        && (!matches!(
                            order.kind.scope(),
                            actions::Scope::Target | actions::Scope::TransportTarget
                        ) || view.own.iter().any(|o| o.id == order.arg1)
                            || history[seat].iter().any(|ids| ids.contains(&order.arg1)))
                    {
                        let request = if order.kind.path() {
                            paths.prepare(&checks, ext, &order, commands.len())
                        } else {
                            checks.validate_with(&order, ext).map(Some)
                                .or_else(|| checks.march_request(&order, ext).then_some(None))
                        };
                        if let Some(Some(command)) = request {
                            if let Some(rows) = positions.as_mut() { rows.push(Some(commands.len())); }
                            if review.is_some() {
                                review_pending.push((commands.len(), review::describe(
                                    &checks, &game.owners, ext, batch_index, &order, &command,
                                )));
                            }
                            commands.push(CommandEnvelope::new(owner, frame + 1, command));
                        } else if request.is_some() {
                            if let Some(rows) = positions.as_mut() { rows.push(None); }
                        } else {
                            rejected = true;
                        }
                    } else {
                        rejected = true;
                    }
                }
                if rejected {
                    commands.truncate(start);
                    review_pending.truncate(review_start);
                    if let Some(seq) = strict {
                        writeln!(output, "REJECT {seat} {seq}")?;
                        output.flush()?;
                    }
                } else {
                    if paths.stage(owner, frame + 1, &mut commands, &mut links) {
                        pending_commits.push(owner);
                    }
                    if let Some(rows) = positions {
                        receipt = Some((seat, ack[seat], rows));
                    }
                }
            }
        }
        // Native factories exit through the engine's AI factory lifecycle.
        for (seat, &owner) in controlled.iter().enumerate() {
            for &category in MOBILE_LANES {
                if let Some(held) = factory(sim, owner, category).and_then(|f| f.complete_object())
                {
                    commands.push(CommandEnvelope::new(
                        owner,
                        frame + 1,
                        Command::PlaceProducedMobile { category },
                    ));
                    if let Some(id) = held.entity_id {
                        deliveries.push((seat, id));
                    }
                }
            }
        }
        let advance_started = Instant::now();
        let mut next = game
            .scene
            .runtime
            .advance_frame(
                &commands,
                cfg.tick_ms,
                TickLane::Ordinary,
                &mut FrameEffects::empty(),
            )
            .map_err(|e| anyhow::anyhow!("{e:?}"))?;
        let elapsed = advance_started.elapsed();
        advance_time += elapsed;
        let hash = next.tick.state_hash;
        if next.tick.frame_committed {
            let minute = (frame / frames_per_minute) as usize;
            if minute == frame_times.len() {
                frame_times.push(Vec::with_capacity(frames_per_minute as usize));
            }
            frame_times[minute].push(elapsed.as_secs_f64() * 1000.0);
        }
        ensure!(
            !next.tick.frame_committed || hash.is_some(),
            "missing committed frame hash"
        );
        if hash.is_some() {
            let accepted = next.take_admitted_commands();
            if let Some(out) = review.as_mut() {
                review_pending.retain(|(i, _)| links.complete(*i, &commands, &accepted));
                review::admitted(out, &mut review_pending, &commands, &accepted)?;
            }
            if let Some((seat, seq, positions)) = receipt {
                // Report just the ordered admission bits for this seat. Never emit
                // engine IDs, target state, or other seats' commands in a receipt.
                let mut available: Vec<_> = accepted
                    .iter()
                    .filter(|cmd| cmd.owner == game.owners[seat])
                    .collect();
                let bits: String = positions.into_iter().map(|position| {
                        let Some(command) = position.filter(|&i| links.complete(i, &commands, &accepted))
                            .map(|i| &commands[i]) else { return '0'; };
                        if let Some(index) =
                            available.iter().position(|candidate| *candidate == command)
                        {
                            available.swap_remove(index);
                            '1'
                        } else {
                            // Other local/generated admissions need not participate in this batch.
                            '0'
                        }
                    }).collect();
                writeln!(output, "RECEIPT {seat} {seq} {bits}")?;
                output.flush()?;
            }
            for cmd in &accepted {
                if !matches!(cmd.payload, Command::PlaceProducedMobile { .. } | Command::PlanningRecord { .. })
                    && let Some(seat) = game.owners.iter().position(|&id| id == cmd.owner)
                {
                    admitted[seat] += 1;
                    if let Command::LaunchSuperWeapon {
                        sw_type_id,
                        target_rx,
                        target_ry,
                    } = cmd.payload
                    {
                        use vera20k_core::rules::superweapon_type::SuperWeaponKind;
                        let sim = game.scene.sim();
                        match game
                            .scene
                            .runtime
                            .resources
                            .rules
                            .super_weapon(sim.resolve(sw_type_id))
                            .map(|sw| sw.kind)
                        {
                            Some(SuperWeaponKind::ChronoSphere) => {
                                let cell = (target_rx, target_ry);
                                chrono[seat] = (sim
                                    .arena_confirmed_chrono_source(cmd.owner, sw_type_id)
                                    == Some(cell))
                                .then_some((sw_type_id, cell));
                            }
                            Some(SuperWeaponKind::ChronoWarp) => chrono[seat] = None,
                            _ => {}
                        }
                    }
                }
            }
            for &(seat, id) in &deliveries {
                let sim = game.scene.sim();
                if sim
                    .entities()
                    .get(id)
                    .is_some_and(|e| contacts::in_world(sim, id, e))
                {
                    delivered[seat] += 1;
                }
            }
            let record_started = profile.then(Instant::now);
            log.record_tick(next.tick.tick, accepted, hash);
            if let Some(start) = record_started {
                record_time += start.elapsed();
            }
            if realtime {
                let now = Instant::now();
                std::thread::sleep(deadline.saturating_duration_since(now));
                // Do not burst to repay time spent waiting on a controller.
                deadline = deadline.max(now) + period;
            }
            if let Some(live) = live.as_mut() {
                let live_started = profile.then(Instant::now);
                live.frame(log.ticks.last().expect("just recorded a replay tick"))?;
                if let Some(start) = live_started {
                    live_time += start.elapsed();
                }
            }
        }
        if let Some(d) = &cfg.defense {
            decision = d.evaluate(game.scene.sim(), &game.owners, &teams, &mut progress)?;
            if decision.is_some() {
                break true;
            }
            ensure!(next.tick.frame_committed && !next.tick.terminal_score_finalized,
                "engine stopped before defense could be adjudicated");
            continue;
        }
        // The client outcome timer can remain pending after every opposing
        // house has already been defeated. The arena's existing survivor
        // rule must end that match too; no surviving opponent is timed out.
        if next.tick.terminal_score_finalized || !next.tick.frame_committed {
            break true;
        }
        if !cfg.unverified_objective && elimination_complete(game.scene.sim(), &game.owners, cfg) {
            let tail = log.record_arena_score_tail(&mut game.scene.runtime.simulation)?;
            if let Some(live) = live.as_mut() {
                live.frame(tail)?;
            }
            break true;
        }
    };
    let sim_ms = sim_started.elapsed().as_secs_f64() * 1000.0;
    let sim = game.scene.sim();
    if native_ai_proof.is_some() {
        launch::prove_native_ai(sim, &game.owners, cfg.controlled_seats(), &cfg.seats)?;
    }
    let frames = sim.session().tick();
    let (status, winners, reason) = if cfg.unverified_objective {
        ("invalid", Vec::new(), UNVERIFIED)
    } else if let Some(result) = &decision {
        let seats: Vec<_> = teams.iter().enumerate()
            .filter_map(|(seat, &team)| (Some(team) == result.winning_team).then_some(seat))
            .collect();
        ("finished", seats, "Arena defense")
    } else if ended {
        let winners = winners(sim, &game.owners, cfg);
        let reason = if winners.is_empty() {
            "VERA draw"
        } else {
            "VERA victory"
        };
        ("finished", winners, reason)
    } else {
        ("timeout", Vec::new(), "maxFrames reached")
    };
    let state_hash = format!("{:016x}", sim.state_hash());
    if let Some(out) = review.as_mut() { out.flush()?; }
    let replay_started = profile.then(Instant::now);
    log.finish(sim);
    if let (Some(policy), Some(result)) = (&cfg.defense, &decision) {
        let proof = defense::Proof { policy: policy.clone(), decision: result.clone() };
        replay::write_scenario(&log, replay_out, Some(&proof), None, false, &cfg.initial_units)?;
    } else if cfg.unverified_objective || cfg.land_rush_sha256.is_some() {
        replay::write_scenario(
            &log,
            replay_out,
            None,
            cfg.land_rush_sha256.as_deref(),
            true,
            &cfg.initial_units,
        )?;
    } else if !cfg.initial_units.is_empty() {
        replay::write_scenario(&log, replay_out, None, None, false, &cfg.initial_units)?;
    } else {
        ensure!(cfg.defense.is_none(), "missing defense decision");
        replay::write(&log, replay_out)?;
    }
    let replay_time = replay_started.map_or(Duration::ZERO, |s| s.elapsed());
    for seat in 0..controlled.len() {
        if mode(modes, seat) == Mode::Stdio {
            let phase = if winners.is_empty() {
                "draw"
            } else if winners.contains(&seat) {
                "win"
            } else {
                "loss"
            };
            write_view(output, seat, &view::terminal(frames, phase, ack[seat]))?;
        }
    }
    if let Some(live) = live {
        live.seal(log.ending().expect("completed replay has an ending"))?;
    }
    if profile {
        let ms = |span: Duration| span.as_secs_f64() * 1000.0;
        eprintln!(
            "veraPipeline frames={frames} views={views} wallMs={:.3} setupMs={:.3} \
            loopMs={sim_ms:.3} advanceMs={:.3} viewMs={:.3} viewWriteMs={:.3} replyWaitMs={:.3} \
            replayRecordMs={:.3} replayWriteMs={:.3} liveFrameMs={:.3}",
            ms(started.elapsed()),
            ms(sim_started.duration_since(started)),
            ms(advance_time),
            ms(view_time),
            ms(view_write_time),
            ms(reply_wait_time),
            ms(record_time),
            ms(replay_time),
            ms(live_time)
        );
    }
    eprintln!(
        "admitted={admitted:?} mobileDelivered={delivered:?} peakEnemyContacts={peak_contacts:?} \
        stepMs={sim_ms:.1} ms/frame={:.3} wallMs={:.1}",
        sim_ms / frames.max(1) as f64,
        started.elapsed().as_secs_f64() * 1000.0
    );
    for (minute, times) in frame_times.iter_mut().enumerate() {
        times.sort_unstable_by(f64::total_cmp);
        let percentile = |p: usize| times[(times.len() * p).div_ceil(100) - 1];
        eprintln!(
            "veraFrameMs minute={} n={} mean={:.3} p50={:.3} p95={:.3} p99={:.3} max={:.3}",
            minute + 1,
            times.len(),
            times.iter().sum::<f64>() / times.len() as f64,
            percentile(50),
            percentile(95),
            percentile(99),
            percentile(100),
        );
    }
    let endgame_scores = review::seat_endgame_scores(
        game.scene.sim(),
        &game.scene.runtime.resources.rules,
        &game.owners,
    );
    Ok(MatchResult {
        status,
        winner: (winners.len() == 1).then(|| seat_label(winners[0])),
        winners: winners.into_iter().map(seat_label).collect(),
        reason,
        frames,
        orders_sent,
        orders_per_step,
        state_hash,
        effective_mode,
        decision,
        rules_hash: format!("{:016x}", log.header.rules_hash),
        map_hash: format!("{:016x}", game.scene.map.ini.content_hash()),
        native_ai_proof,
        endgame_scores,
    })
}

fn batch_shape_valid(orders: &[actions::Order], limit: usize) -> bool {
    let mut keys = HashSet::with_capacity(orders.len());
    orders.len() <= limit && orders.iter().all(|order| keys.insert(order.key()))
        && actions::paths::compatible(orders)
}

#[cfg(test)]
mod batch_tests {
    use super::*;
    use actions::{Kind, Order};
    use vera20k_core::sim::production::ProductionCategory::Vehicle;

    #[test]
    fn elimination_requires_one_surviving_side_and_an_elimination() {
        let ffa = |_| None;
        assert!(one_surviving_side(&[0], 8, ffa));
        assert!(!one_surviving_side(&[0, 7], 8, ffa));
        assert!(!one_surviving_side(&[], 8, ffa));
        assert!(!one_surviving_side(&[0, 1], 2, |_| Some(0)));
        assert!(one_surviving_side(&[0, 2], 8, |_| Some(1)));
        assert!(!one_surviving_side(&[0, 2], 8, |i| Some(i as u8)));
    }

    #[test]
    fn actor_building_and_queue_keys_apply_across_kinds() {
        let stop = Order::actor(Kind::Stop, 1, 0, 0);
        let cells = [stop.clone(), Order::actor(Kind::GuardCell, 2, 17, 22)];
        assert!(batch_shape_valid(&cells, 2));
        assert!(!batch_shape_valid(&cells, 1));
        assert!(!batch_shape_valid(
            &[stop, Order::actor(Kind::Move, 1, 17, 22)],
            128
        ));
        assert!(!batch_shape_valid(
            &[
                Order::product(Kind::Produce, "FV", Vehicle, (0, 0)),
                Order::product(Kind::Cancel, "MTNK", Vehicle, (0, 0))
            ],
            128
        ));
        assert!(!batch_shape_valid(
            &[
                Order::actor(Kind::SetRally, 10, 2, 3),
                Order::actor(Kind::Sell, 10, 0, 0)
            ],
            128
        ));
    }
}

/// A single mode applies to every controlled seat.
fn mode(modes: &[Mode], seat: usize) -> Mode {
    modes
        .get(seat)
        .or(modes.last())
        .copied()
        .unwrap_or(Mode::Stdio)
}

pub fn seat_label(seat: usize) -> String {
    format!("p{}", seat + 1)
}

fn one_surviving_side(survivors: &[usize], total: usize, team: impl Fn(usize) -> Option<u8>) -> bool {
    if survivors.len() >= total { return false; }
    match survivors {
        [] => false,
        [_] => true,
        [first, rest @ ..] => {
            let side=team(*first);
            side.is_some() && rest.iter().all(|&i| team(i)==side)
        }
    }
}

fn elimination_complete(sim: &Simulation, owners: &[InternedId], cfg: &MatchConfig) -> bool {
    let survivors: Vec<_> = owners.iter().enumerate().filter_map(|(seat, owner)| {
        let house=sim.houses().get(owner).expect("launched house still registered");
        (!house.is_defeated()).then_some(seat)
    }).collect();
    one_surviving_side(&survivors, owners.len(), |i| cfg.seats[i].team)
}

/// Winning seats in seat order; empty is a draw. Houses the engine declared
/// winners take precedence except when the only surviving team is explicit.
/// Offline GameExit can flag just the local viewpoint in a team victory.
fn winners(sim: &Simulation, owners: &[InternedId], cfg: &MatchConfig) -> Vec<usize> {
    let houses: Vec<_> = owners
        .iter()
        .map(|owner| {
            sim.houses()
                .get(owner)
                .expect("launched house still registered")
        })
        .collect();
    let lost = |h: &vera20k_core::sim::house_state::HouseState| h.has_lost() || h.is_defeated();
    let all = houses.len();
    let won: Vec<_> = (0..all)
        .filter(|&i| houses[i].has_won() && !lost(houses[i]))
        .collect();
    let survivors: Vec<_> = (0..all).filter(|&i| !lost(houses[i])).collect();
    if one_surviving_side(&survivors, all, |i| cfg.seats[i].team) {
        survivors
    } else if won.len() < all {
        won
    } else {
        Vec::new()
    }
}

/// Controller capabilities are distinct from the room's technology switches.
pub fn view_extensions(cfg: &MatchConfig) -> Extensions {
    Extensions {
        // The engine applies SuperWeapons to DisableableFromShell types.
        // Other granted abilities (e.g. paradrops) share the same order path.
        superweapons: cfg.full() || cfg.superweapons,
        paid_superweapons: cfg.allow_paid_superweapons,
        power_toggle: cfg.allow_power_toggle,
        set_archive: cfg.allow_set_archive,
        terrain_gems: cfg.terrain_gems,
        harvest_cargo: cfg.harvest_cargo,
        map_objects: cfg.map_objects,
        player_roster: cfg.player_roster,
        own_veterancy: cfg.own_veterancy,
        map_knowledge: cfg.map_knowledge,
        public_visuals: cfg.public_visuals,
        strategic_movement: cfg.strategic_movement,
        native_paths: cfg.native_paths && cfg.strategic_movement,
        undeploy: cfg.undeploy,
        ..Extensions::default()
    }
}

fn project_seat<'a>(checks: &'a actions::Checks<'a>, ack: u64, ext: actions::Extensions,
    memory: Option<&mut view::TerrainMemory>, map: Option<&view::ExplorationMap>) -> view::View<'a> {
    match (map, memory) {
        (Some(m), mem) => view::observe_map(checks, ack, ext, mem, m),
        (None, Some(mem)) => view::observe_delta(checks, ack, ext, mem),
        _ => view::observe_with(checks, ack, ext),
    }
}

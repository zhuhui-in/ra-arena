//! ARENA-PATCH(19): replay support for the host's dev-only `initialUnits`.
//! The same placement logic runs before the startup session is restored and
//! before the recorded initial hash is checked, so the viewer and verifier
//! rebuild the configured frame-zero objects through the engine's ordinary
//! construction funnel. Ranked replays never carry `arena_initial_units`.

use anyhow::{Context, Result, anyhow, ensure};
use serde::{Deserialize, Serialize};

use crate::map::{
    entities::EntityCategory,
    resolved_terrain::{NativeCellQuery, zone_class},
};
use crate::rules::{
    object_type::{ObjectCategory, ObjectType},
    ruleset::RuleSet,
};
use crate::sim::{
    build_site::can_place_building_at,
    cell_rect::cell_is_in_playfield_height_aware,
    intern::InternedId,
    mission::{MissionId, MissionType},
    world::{FrameEffects, PlacementEvidence, Simulation},
};

use super::MatchStartBlueprint;

/// One host-configured frame-zero object recorded in `arena_initial_units`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ArenaInitialUnit {
    /// Zero-based seat index (humans first, then native AI opponents).
    pub seat: usize,
    /// Rule object id, e.g. `HTNK` (Rhino Heavy Tank) or `NALASR` (Sentry Gun).
    #[serde(rename = "type")]
    pub type_id: String,
    #[serde(default)]
    pub x: Option<u16>,
    #[serde(default)]
    pub y: Option<u16>,
    #[serde(default)]
    pub facing: Option<u8>,
}

/// Apply recorded initial objects to the freshly loaded replay world before
/// its startup session is restored and frame-zero hash is verified.
pub(crate) fn apply_replay(
    sim: &mut Simulation,
    rules: &RuleSet,
    blueprint: &MatchStartBlueprint,
    units: &[ArenaInitialUnit],
) -> Result<()> {
    if units.is_empty() {
        return Ok(());
    }
    for (index, unit) in units.iter().enumerate() {
        ensure!(
            !unit.type_id.trim().is_empty()
                && unit.type_id.len() <= 24
                && unit.type_id.bytes().all(|b| b.is_ascii_graphic()),
            "invalid initialUnits[{index}] type"
        );
        ensure!(
            unit.x.is_some() == unit.y.is_some(),
            "initialUnits[{index}] needs both x and y, or neither"
        );
    }
    let seats = blueprint.seat_start_waypoints()?;
    let mut owners = Vec::with_capacity(seats.len());
    let mut starts = Vec::with_capacity(seats.len());
    for (index, (human, waypoint)) in seats.iter().copied().enumerate() {
        let owner = *sim
            .session()
            .start_slot_houses()
            .get(&waypoint)
            .ok_or_else(|| anyhow!("seat {index} start waypoint {waypoint} has no house"))?;
        let house = sim
            .houses()
            .get(&owner)
            .ok_or_else(|| anyhow!("seat {index} house {owner:?} is missing"))?;
        ensure!(
            !house.multiplay_passive() && house.is_human() == human,
            "seat {index} start waypoint {waypoint} did not resolve to the expected house kind"
        );
        let cell = *sim
            .session()
            .mp_start_waypoints()
            .get(&waypoint)
            .ok_or_else(|| anyhow!("seat {index} start waypoint {waypoint} is missing from the map"))?;
        owners.push(owner);
        starts.push(cell);
    }
    ensure!(
        owners
            .iter()
            .enumerate()
            .all(|(i, id)| !owners[..i].contains(id)),
        "initialUnits start waypoints share a house"
    );
    let controlled = seats.iter().filter(|(human, _)| *human).count();
    apply(sim, rules, &owners, &starts, controlled, units)
        .with_context(|| "replay initialUnits placement failed")
}

const MOBILE_FALLBACK_RADIUS: i32 = 8;

/// Place every configured initial object. `owners[seat]` is the seat's house
/// and `starts[seat]` its start cell.
fn apply(
    sim: &mut Simulation,
    rules: &RuleSet,
    owners: &[InternedId],
    starts: &[(u16, u16)],
    controlled: usize,
    units: &[ArenaInitialUnit],
) -> Result<()> {
    for (index, unit) in units.iter().enumerate() {
        let owner = *owners
            .get(unit.seat)
            .ok_or_else(|| anyhow!("initialUnits[{index}] seat {} out of range", unit.seat))?;
        let object = rules
            .object(&unit.type_id)
            .ok_or_else(|| anyhow!("initialUnits[{index}] type {} is not in rules", unit.type_id))?;
        let (start_x, start_y) = starts
            .get(unit.seat)
            .copied()
            .ok_or_else(|| anyhow!("initialUnits[{index}] seat {} has no start", unit.seat))?;
        let explicit = unit.x.is_some();
        let (rx, ry) = match (unit.x, unit.y) {
            (Some(x), Some(y)) => (x, y),
            _ => (start_x, start_y),
        };
        let facing = unit.facing.unwrap_or(0);
        let owner_name = sim.resolve(owner).to_owned();
        let category = object.category;
        let placed = place_one(
            sim,
            rules,
            object,
            owner,
            &owner_name,
            (rx, ry),
            facing,
            explicit,
        )
        .map_err(|reason| {
            anyhow!(
                "initialUnits[{index}] {} for seat {} at ({rx},{ry}): {reason}",
                unit.type_id,
                unit.seat
            )
        })?;
        let mission = match category {
            ObjectCategory::Building => MissionType::Guard,
            _ if unit.seat < controlled => MissionType::Guard,
            _ => MissionType::AreaGuard,
        };
        if category == ObjectCategory::Building {
            // Leave the building standing finished, as an authored frame-zero
            // building does: Idle body plus grand opening for `actually_placed`.
            sim.finish_initial_unit_building(placed, rules);
        }
        let _ = sim.mission_assign_exact(
            placed,
            MissionId::from_known(mission),
            sim.session().binary_frame(),
        );
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn place_one(
    sim: &mut Simulation,
    rules: &RuleSet,
    object: &ObjectType,
    owner: InternedId,
    owner_name: &str,
    (rx, ry): (u16, u16),
    facing: u8,
    explicit: bool,
) -> std::result::Result<u64, String> {
    let z = cell_level(sim, rx, ry);
    let id = sim
        .construct_object_limbo_at_height(
            object.id.as_str(),
            owner_name,
            rx,
            ry,
            facing,
            z,
            rules,
            &mut FrameEffects::empty(),
        )
        .ok_or_else(|| "engine could not construct the object".to_owned())?;
    let candidates = if explicit {
        vec![(rx, ry)]
    } else {
        ring_candidates(sim, (rx, ry), MOBILE_FALLBACK_RADIUS)
    };
    for (cx, cy) in candidates {
        let placeable = match object.category {
            ObjectCategory::Building => {
                building_placeable(sim, rules, object, owner, cx, cy)
            }
            _ => mobile_placeable(sim, object.category, cx, cy),
        };
        if !placeable {
            continue;
        }
        let cz = cell_level(sim, cx, cy);
        if let Some(placed) = sim.reveal_constructed_object_at_height(
            id,
            cx,
            cy,
            facing,
            cz,
            PlacementEvidence::EvaluateMark,
            rules,
            &mut FrameEffects::empty(),
        ) {
            return Ok(placed);
        }
    }
    sim.discard_constructed_limbo(id, rules, &mut FrameEffects::empty());
    if explicit {
        Err("cell cannot accept the object".to_owned())
    } else {
        Err(format!(
            "no free cell within {MOBILE_FALLBACK_RADIUS} cells of the seat start"
        ))
    }
}

fn cell_level(sim: &Simulation, rx: u16, ry: u16) -> u8 {
    sim.resolved_terrain()
        .and_then(|terrain| terrain.cell(rx, ry))
        .map_or(0, |cell| cell.level)
}

fn ring_candidates(sim: &Simulation, (x, y): (u16, u16), radius: i32) -> Vec<(u16, u16)> {
    let width = sim
        .resolved_terrain()
        .map_or(512, |terrain| terrain.width() as u16);
    let height = sim
        .resolved_terrain()
        .map_or(512, |terrain| terrain.height() as u16);
    let mut out = vec![(x, y)];
    for r in 1..=radius {
        for dy in -r..=r {
            for dx in -r..=r {
                if dx.abs().max(dy.abs()) != r {
                    continue;
                }
                let (cx, cy) = (i32::from(x) + dx, i32::from(y) + dy);
                if cx >= 0 && cy >= 0 && cx < i32::from(width) && cy < i32::from(height) {
                    out.push((cx as u16, cy as u16));
                }
            }
        }
    }
    out
}

/// Mirrors `starting_object_cell_placeable` for mobility/occupancy.
fn mobile_placeable(
    sim: &Simulation,
    category: ObjectCategory,
    rx: u16,
    ry: u16,
) -> bool {
    if !cell_is_in_playfield_height_aware(
        (i32::from(rx), i32::from(ry)),
        sim.playfield_bounds(),
        sim.resolved_terrain(),
    ) {
        return false;
    }
    if let Some(occupancy) = sim.occupancy().get(rx, ry) {
        let compatible_infantry = category == ObjectCategory::Infantry
            && occupancy
                .first()
                .and_then(|occupant| sim.entities().get(occupant.entity_id))
                .is_some_and(|entity| entity.category() == EntityCategory::Infantry)
            && occupancy
                .iter()
                .filter(|occupant| occupant.sub_cell.is_some())
                .count()
                < 5;
        if !compatible_infantry {
            return false;
        }
    }
    let Some(cell) = sim.resolved_terrain().and_then(|terrain| terrain.cell(rx, ry)) else {
        return false;
    };
    if cell.overlay_blocks || cell.terrain_object_blocks {
        return false;
    }
    if cell.has_bridge_deck && cell.bridge_walkable {
        return true;
    }
    cell.zone_type == zone_class::GROUND
}

fn building_placeable(
    sim: &Simulation,
    rules: &RuleSet,
    object: &ObjectType,
    owner: InternedId,
    rx: u16,
    ry: u16,
) -> bool {
    let cells = sim.resolved_terrain().map(NativeCellQuery::isolated);
    sim.effective_shared_cell_dummy().detached(|| {
        can_place_building_at(
            sim.playfield_bounds(),
            sim.object_placement_scope_depth(),
            sim.occupancy(),
            sim.raw_cell_occupation(),
            sim.entities(),
            sim.interner(),
            sim.terrain_objects(),
            sim.session(),
            sim.debug_tools(),
            sim.houses(),
            sim.resolved_terrain(),
            sim.overlay_grid(),
            rules,
            Some(rules.overlay_registry()),
            object,
            (rx as i16, ry as i16),
            Some(owner),
            cells.as_ref(),
            None,
        )
    })
}

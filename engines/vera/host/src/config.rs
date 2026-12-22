use std::{
    env, fs,
    path::{Path, PathBuf},
};

use anyhow::{Context, Result, bail, ensure};
use serde::{Deserialize, Serialize};

pub use crate::protocol::MAX_ORDERS_PER_STEP;
/// Every seat needs its own start waypoint (0..=7) and retail colour (8).
pub const MAX_SEATS: usize = 8;
/// Native Skirmish teams A..D.
pub const MAX_TEAMS: u8 = 4;

fn max_orders_per_step() -> usize {
    MAX_ORDERS_PER_STEP
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SeatConfig {
    pub name: String,
    #[serde(alias = "side")]
    pub country: usize,
    pub color: u8,
    #[serde(alias = "start", alias = "waypoint")]
    pub start_waypoint: u8,
    /// Seats on the same team start allied; `None` plays for itself.
    #[serde(default)]
    pub team: Option<u8>,
    /// A built-in AI house instead of a controlled seat. Native seats
    /// follow every controlled seat.
    #[serde(default)]
    pub native_ai: bool,
    /// Optional native AI difficulty: "easy", "normal"/"medium", or "hard"/"brutal" (default).
    #[serde(default)]
    pub difficulty: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct InitialUnit {
    /// Zero-based seat index (matches `seats` order).
    pub seat: usize,
    /// Rule object id, e.g. `HTNK` (Rhino Heavy Tank) or `NALASR` (Sentry Gun).
    #[serde(rename = "type")]
    pub type_id: String,
    /// Optional absolute map cell; omitted places at/near the seat's start.
    #[serde(default)]
    pub x: Option<u16>,
    #[serde(default)]
    pub y: Option<u16>,
    #[serde(default)]
    pub facing: Option<u8>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct MatchConfig {
    /// Stock MPModesMD row, never a lobby list index.
    pub stock_mode: Option<i32>,
    /// Optional for older rooms. New explicit launches pin the selected INI chain.
    pub stock_layer: Option<crate::launch::ModeLayer>,
    #[serde(default)]
    pub rule_chunks: bool,
    pub defense: Option<crate::defense::Defense>,
    /// An experimental room with no authoritative victory conditions.
    #[serde(default)]
    pub unverified_objective: bool,
    pub map: String,
    /// Source bytes from map-info. Optional for pre-pin engine configurations.
    pub map_sha256: Option<String>,
    pub land_rush_sha256: Option<String>,
    pub seed: u32,
    pub seats: Vec<SeatConfig>,
    /// Dev/self-test only: explicit frame-zero objects per seat. Replaces the
    /// random starting force when non-empty; requires tactical rules and
    /// `unitCount: 0`.
    #[serde(default)]
    pub initial_units: Vec<InitialUnit>,
    pub native_ai_side: Option<usize>,
    #[serde(default = "credits")]
    pub starting_credits: i32,
    pub unit_count: Option<i32>,
    pub bases: Option<bool>,
    pub rules: Option<Rules>,
    pub short_game: Option<bool>,
    #[serde(default)]
    pub superweapons: bool,
    #[serde(default)]
    pub allow_power_toggle: bool,
    #[serde(default)]
    pub allow_set_archive: bool,
    #[serde(default)]
    pub allow_paid_superweapons: bool,
    /// Negotiated launch option: mark visible gem cells as `t x y 5 gems`.
    /// Hosts that predate it reject the unknown key, so Arena only writes it
    /// after the host advertises `terrain-gems` in `--version`.
    #[serde(default)]
    pub terrain_gems: bool,
    /// Negotiated launch option: report own-harvester bale counts as a
    /// trailing `cargo n` field on `o` rows. Same negotiation rule as
    /// `terrain_gems`: controllers predating the column treat any unknown
    /// trailing field as a protocol error, so the host emits it only when
    /// the controller opted in by writing this key.
    #[serde(default)]
    pub harvest_cargo: bool,
    /// Negotiated launch option: send terrain as `t`/`r` diffs against the
    /// previous view of the same seat instead of the full visible set.
    #[serde(default)]
    pub terrain_delta: bool,
    /// Negotiated launch option: `object`/`overlay` marks on `t` rows and
    /// `garrison` columns on occupiable buildings (see docs/vera-protocol.md).
    #[serde(default)]
    pub map_objects: bool,
    /// Public seat roster and ownership of visible contacts (`player-roster`).
    #[serde(default)]
    pub player_roster: bool,
    /// Visible rank of the observing seat's own units (0, 1, or 3).
    #[serde(default)]
    pub own_veterancy: bool,
    #[serde(default)]
    pub map_knowledge: bool,
    #[serde(default)]
    pub public_visuals: bool,
    #[serde(default)]
    pub strategic_movement: bool,
    /// Opt in only when the VR1 controller negotiates native-paths-v1.
    #[serde(default)]
    pub native_paths: bool,
    /// Only project the new VR1 candidate to controllers that can parse it.
    #[serde(default)]
    pub undeploy: bool,
    #[serde(default = "tick_ms")]
    pub tick_ms: u32,
    #[serde(default = "interval_frames")]
    pub interval_frames: u64,
    pub max_frames: Option<u64>,
    pub max_game_minutes: Option<u64>,
    #[serde(default = "max_orders_per_step")]
    pub max_orders_per_step: usize,
    pub game_speed: Option<i32>,
    pub mcv_redeploy: Option<bool>,
    pub shroud: Option<bool>,
    pub fog_of_war: Option<bool>,
    pub crates: Option<bool>,
    /// Legacy launch field accepted for compatibility with external controllers.
    /// The host does not use it; in-game rally orders are separate.
    #[serde(default)]
    pub rally: Option<[i32; 2]>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Rules {
    Full,
    Tactical,
}

fn credits() -> i32 {
    10_000
}
fn tick_ms() -> u32 {
    22
}
fn interval_frames() -> u64 {
    16
}

pub fn stock_mode(row: i32) -> Result<vera20k_core::skirmish_launch::SkirmishLaunchMode> {
    ensure!(matches!(row, 1..=3 | 5..=9), "unsupported stock mode {row}");
    vera20k_core::skirmish_launch::SkirmishLaunchMode::stock(row)
        .with_context(|| format!("missing stock mode row {row}"))
}

impl MatchConfig {
    pub fn load(path: &Path) -> Result<Self> {
        let mut cfg: Self = serde_json::from_slice(&fs::read(path)?)
            .with_context(|| format!("invalid match config {}", path.display()))?;
        let map = Path::new(&cfg.map);
        let relative = path.parent().unwrap_or(Path::new(".")).join(map);
        if map.is_absolute() || relative.is_file() || map.components().count() > 1 {
            cfg.map = relative
                .canonicalize()?
                .to_str()
                .context("map path must be UTF-8")?
                .into();
        }
        cfg.validate()?;
        Ok(cfg)
    }

    pub fn full(&self) -> bool {
        self.bases.unwrap_or(self.rules != Some(Rules::Tactical))
    }

    pub fn units(&self) -> i32 {
        if self.unit_count.is_none() && !self.initial_units.is_empty() {
            return 0;
        }
        self.unit_count.unwrap_or(if self.full() { 0 } else { 4 })
    }

    /// Legacy `nativeAiSide` makes seat 2 of a duel the built-in AI.
    pub fn native_seat(&self, seat: usize) -> bool {
        self.seats
            .get(seat)
            .is_some_and(|s| s.native_ai || (self.native_ai_side.is_some() && seat == 1))
    }

    pub fn controlled_seats(&self) -> usize {
        (0..self.seats.len())
            .filter(|&seat| !self.native_seat(seat))
            .count()
    }

    pub fn native_seats(&self) -> usize {
        self.seats.len() - self.controlled_seats()
    }

    pub fn hz(&self) -> Option<u32> {
        let hz = 1000u32.checked_div(self.tick_ms)?;
        (1000u32.checked_div(hz)? == self.tick_ms).then_some(hz)
    }

    pub fn frame_cap(&self) -> Result<u64> {
        let hz = self
            .hz()
            .context("tickMs cannot be represented by an integer replay tick rate")?;
        if let Some(minutes) = self.max_game_minutes {
            ensure!((1..=60).contains(&minutes), "maxGameMinutes out of range");
        }
        let cap = match (self.max_frames, self.max_game_minutes) {
            (Some(frames), _) => frames,
            (None, Some(minutes)) => minutes * 60 * u64::from(hz),
            (None, None) if self.full() => 10 * 60 * u64::from(hz),
            (None, None) => 4500,
        };
        ensure!(
            (1..=i32::MAX as u64).contains(&cap),
            "maxFrames out of range"
        );
        Ok(cap)
    }

    pub fn validate(&self) -> Result<()> {
        ensure!(
            (1..=MAX_ORDERS_PER_STEP).contains(&self.max_orders_per_step),
            "maxOrdersPerStep out of range"
        );
        ensure!(!self.map.trim().is_empty(), "map is required");
        if self.unverified_objective {
            ensure!(self.stock_mode.is_some() && self.defense.is_none(),
                "unverified objectives require an explicit mode without defense");
        }
        if let Some(pin) = &self.land_rush_sha256 {
            ensure!(pin == crate::launch::LAND_RUSH && self.stock_mode == Some(6)
                && self.stock_layer.is_some() && self.map_sha256.is_some()
                && !self.unverified_objective && self.defense.is_none(),
                "Land Rush requires the reviewed declaration, pinned Duel layer and ordinary victory");
        }
        ensure!(self.stock_layer.is_none() || self.stock_mode.is_some(),
            "stockLayer requires an explicit stockMode");
        if let Some(row) = self.stock_mode {
            let mode = stock_mode(row)?;
            if let Some(layer) = &self.stock_layer {
                layer.validate(&mode)?;
            }
            if row == 3 {
                ensure!(self.defense.is_some() || self.unverified_objective,
                    "cooperative requires defense or an unverified objective");
                ensure!(self.seats.len() == 4 && self.controlled_seats() == 2
                    && self.seats.iter().enumerate().all(|(i, s)| {
                        s.team == Some((i / 2) as u8) && (s.start_waypoint / 2) == (i / 2) as u8
                    }), "cooperative requires two allied controllers and two opposing native AI starts");
            }
            if row == 9 {
                ensure!(self.seats.iter().all(|s| s.team.is_some()), "teamgame requires explicit teams");
            }
            if row == 2 {
                ensure!(self.seats.iter().all(|s| s.team.is_none()), "freeforall prohibits teams");
            }
            ensure!(self.full(), "stock mode requires full rules");
        }
        let cap = self.frame_cap()?;
        if let Some(d) = &self.defense {
            d.check_clock(Some(self.interval_frames))?;
            ensure!(self.stock_mode.is_some() && d.deadline_frame <= cap,
                "defense requires an explicit stock mode and sufficient frames");
        }
        ensure!(
            (1..=i32::MAX as u64).contains(&self.interval_frames),
            "intervalFrames out of range"
        );
        ensure!(
            (0..=100_000).contains(&self.starting_credits),
            "startingCredits out of range"
        );
        ensure!(
            ((if self.full() || !self.initial_units.is_empty() { 0 } else { 1 })..=10)
                .contains(&self.units()),
            "unitCount out of range"
        );
        if !self.initial_units.is_empty() {
            ensure!(!self.full(), "initialUnits requires rules: tactical");
            ensure!(self.units() == 0, "initialUnits requires unitCount: 0");
            ensure!(
                self.stock_mode.is_none()
                    && self.defense.is_none()
                    && self.land_rush_sha256.is_none()
                    && !self.unverified_objective,
                "initialUnits is dev-only and cannot use stock modes, defense, Land Rush or unverified objectives"
            );
            for unit in &self.initial_units {
                ensure!(
                    unit.seat < self.seats.len(),
                    "initialUnits seat out of range"
                );
                ensure!(
                    !unit.type_id.trim().is_empty()
                        && unit.type_id.len() <= 24
                        && unit.type_id.bytes().all(|b| b.is_ascii_graphic()),
                    "invalid initialUnits type"
                );
                ensure!(
                    unit.x.is_some() == unit.y.is_some(),
                    "initialUnits needs both x and y, or neither"
                );
                ensure!(
                    unit.x.is_none_or(|x| x < 512) && unit.y.is_none_or(|y| y < 512),
                    "initialUnits cell out of range"
                );
            }
        }
        ensure!(
            self.full() || self.short_game != Some(true),
            "shortGame requires bases"
        );
        if let (Some(rules), Some(bases)) = (self.rules, self.bases) {
            ensure!((rules == Rules::Full) == bases, "rules and bases disagree");
        }
        ensure!(
            (2..=MAX_SEATS).contains(&self.seats.len()),
            "a match needs 2..={MAX_SEATS} seats"
        );
        for seat in &self.seats {
            ensure!(
                !seat.name.trim().is_empty()
                    && seat.name.len() <= 32
                    && !seat.name.chars().any(char::is_control),
                "invalid seat name"
            );
            ensure!(
                seat.country < 10 && seat.start_waypoint < 8 && seat.color < 8,
                "country, color or waypoint out of range"
            );
            ensure!(
                seat.team.is_none_or(|team| team < MAX_TEAMS),
                "team must be 0..{MAX_TEAMS}"
            );
            ensure!(
                seat.difficulty.as_deref().is_none_or(|d| matches!(
                    d,
                    "easy" | "normal" | "medium" | "hard" | "brutal"
                ) || (cfg!(vera_adaptive) && d == "vera")),
                "unsupported native AI difficulty for this host"
            );
        }
        for (i, a) in self.seats.iter().enumerate() {
            for b in &self.seats[i + 1..] {
                ensure!(
                    a.start_waypoint != b.start_waypoint && a.color != b.color,
                    "seats need distinct waypoints and colors"
                );
                ensure!(
                    !a.name.eq_ignore_ascii_case(&b.name),
                    "seats need distinct names"
                );
            }
        }
        let first = self.seats[0].team;
        ensure!(
            first.is_none() || self.seats.iter().any(|seat| seat.team != first),
            "every seat is on the same team"
        );
        let controlled = self.controlled_seats();
        ensure!(controlled >= 1, "a match needs a controlled seat");
        ensure!(self.seats[..controlled].iter().all(|s| s.difficulty.as_deref() != Some("vera")),
            "vera requires a native seat");
        if self.seats[controlled..].iter().any(|s| s.difficulty.as_deref() == Some("vera")) {
            ensure!(self.seats[controlled..].iter().all(|s| s.difficulty.as_deref() == Some("vera")),
                "cannot mix adaptive and classic AI");
        }
        ensure!(
            (controlled..self.seats.len()).all(|seat| self.native_seat(seat)),
            "native AI seats must follow every controlled seat"
        );
        if let Some(side) = self.native_ai_side {
            ensure!(
                self.seats.len() == 2 && side == self.seats[1].country,
                "nativeAiSide must match seat 2 country of a duel"
            );
        }
        ensure!(
            self.full() || controlled == self.seats.len(),
            "native skirmish requires bases"
        );
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frame_cap_uses_replay_hz_unless_overridden() -> Result<()> {
        let mut cfg: MatchConfig =
            serde_json::from_str(include_str!("../../../../examples/vera-match.json"))?;
        assert_eq!(cfg.frame_cap()?, 27_000);
        cfg.tick_ms = 66;
        cfg.max_game_minutes = Some(12);
        assert_eq!(cfg.frame_cap()?, 10_800);
        cfg.max_frames = Some(900);
        assert_eq!(cfg.frame_cap()?, 900);
        cfg.max_game_minutes = Some(61);
        assert!(cfg.frame_cap().is_err());
        cfg.max_game_minutes = None;
        cfg.max_frames = None;
        cfg.rules = Some(Rules::Tactical);
        assert_eq!(cfg.frame_cap()?, 4500);
        Ok(())
    }

    #[test]
    fn terrain_gems_defaults_off_and_parses_when_negotiated() -> Result<()> {
        let cfg: MatchConfig =
            serde_json::from_str(include_str!("../../../../examples/vera-match.json"))?;
        assert!(!cfg.terrain_gems);
        let cfg: MatchConfig =
            serde_json::from_str(r#"{"map":"m.map","seed":1,"seats":[],"terrainGems":true}"#)?;
        assert!(cfg.terrain_gems);
        Ok(())
    }

    fn seats(json: &str) -> Result<MatchConfig> {
        let cfg: MatchConfig = serde_json::from_str(&format!(
            r#"{{"map":"m.map","seed":1,"rules":"full","seats":[{json}]}}"#
        ))?;
        cfg.validate()?;
        Ok(cfg)
    }

    #[test]
    fn free_for_all_teams_and_trailing_native_seats() -> Result<()> {
        let seat = |i: u8, extra: &str| {
            format!(r#"{{"name":"s{i}","country":0,"color":{i},"startWaypoint":{i}{extra}}}"#)
        };
        let ffa = (0..8).map(|i| seat(i, "")).collect::<Vec<_>>().join(",");
        assert_eq!(seats(&ffa)?.controlled_seats(), 8);
        let mixed = [
            seat(0, r#","team":0"#),
            seat(1, r#","team":0"#),
            seat(2, r#","team":1,"nativeAi":true"#),
            seat(3, r#","team":1,"nativeAi":true"#),
        ]
        .join(",");
        let mut cfg = seats(&mixed)?;
        cfg.unverified_objective = true;
        assert!(cfg.validate().is_err());
        cfg.stock_mode = Some(3);
        cfg.validate()?;
        cfg.unverified_objective = false;
        assert!(cfg.validate().is_err());
        assert_eq!((cfg.controlled_seats(), cfg.native_seats()), (2, 2));
        let nine = (0..9)
            .map(|i| seat(i % 8, ""))
            .collect::<Vec<_>>()
            .join(",");
        assert!(seats(&nine).is_err());
        let interleaved = [seat(0, r#","nativeAi":true"#), seat(1, "")].join(",");
        assert!(seats(&interleaved).is_err());
        let one_team = [seat(0, r#","team":2"#), seat(1, r#","team":2"#)].join(",");
        assert!(seats(&one_team).is_err());
        let shared = [seat(0, ""), seat(1, ""), seat(1, "")].join(",");
        assert!(seats(&shared).is_err());
        Ok(())
    }
}

pub fn game_dir(cli: Option<PathBuf>) -> Result<PathBuf> {
    let dir = match cli
        .or_else(|| env::var_os("RA_ARENA_GAME_DIR").map(PathBuf::from))
        .or_else(|| env::var_os("RA2_DIR").map(PathBuf::from))
    {
        Some(path) => path,
        None => {
            #[derive(Deserialize)]
            #[serde(rename_all = "camelCase")]
            struct Local {
                game_dir: PathBuf,
            }
            let bytes = match fs::read("arena.local.json") {
                Ok(bytes) => bytes,
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                    bail!(
                        "set --ra2-dir, RA_ARENA_GAME_DIR, RA2_DIR, or gameDir in arena.local.json"
                    )
                }
                Err(e) => return Err(e.into()),
            };
            serde_json::from_slice::<Local>(&bytes)
                .context("invalid arena.local.json")?
                .game_dir
        }
    };
    ensure!(
        !dir.as_os_str().to_string_lossy().trim().is_empty(),
        "empty retail game path"
    );
    let dir = std::path::absolute(dir)?;
    let names: Vec<_> = fs::read_dir(&dir)
        .with_context(|| format!("cannot read {}", dir.display()))?
        .map(|entry| entry.map(|e| e.file_name()))
        .collect::<std::io::Result<_>>()?;
    for required in ["gamemd.exe", "ra2md.mix"] {
        ensure!(
            names.iter().any(|n| n.eq_ignore_ascii_case(required)),
            "{} must contain {required}",
            dir.display()
        );
    }
    Ok(dir)
}

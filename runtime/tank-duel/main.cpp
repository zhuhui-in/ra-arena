// tank-duel: 1v1 HTNK duel bot for VERA20K on Flat25x25, tuned against an attack-only P2.
//
// Strategy (from tank_sim research):
//  - Full HP: get face-to-face aligned (same x or same y as enemy) and let the enemy
//    walk into 5-cell range, then stand and shoot.
//  - HP < 50%: run a direction-specific dodge script (relative to the enemy bearing
//    N/E/S/W captured at trigger), then keep attacking.
#include "ra_arena_bot.hpp"

#include <cmath>
#include <cstdlib>
#include <string>
#include <vector>

namespace {

using ra_arena::Value;

char g_dodge_dir = 0;   // 'N' | 'E' | 'S' | 'W' | 0 (no recipe)
int g_dodge_t0 = -1;    // tick at which recipe rel = 0
int g_dodge_dist = 0;   // enemy cell distance at trigger
double g_last_enemy_fire = -1e9;  // estimated frame of the last observed P2 shot
constexpr double kRofFrames = 66.0;  // P2 shot period: 65 + jitter(0..2)
constexpr double kEnemyShellSpeedFactor = 0.933;

// Estimate P2's latest fire frame from shells visible in this tick's view.
// VERA samples the view every 16 frames, while a shell flies ~11 frames, so a
// shell is seen at most once (at the tick boundary right after it was fired).
void observe_enemy_shells(const Value& view, int frame, int ux, int uy, int ex, int ey) {
    const auto& shells = view["enemyProjectiles"].array();
    if (shells.empty()) return;
    double ux_c = ux * 256.0 + 128.0, uy_c = uy * 256.0 + 128.0;
    double ex_c = ex * 256.0 + 128.0, ey_c = ey * 256.0 + 128.0;
    double D = std::hypot(ux_c - ex_c, uy_c - ey_c);
    double vh = kEnemyShellSpeedFactor * std::floor(std::sqrt(D * 7.2));
    if (vh <= 1.0) return;
    for (const Value& p : shells) {
        double d = std::hypot(double(p["x"].integer()) - ex_c, double(p["y"].integer()) - ey_c);
        int elapsed = (int)(d / vh + 0.5);
        double fe = double(frame) - elapsed + 1.0;  // +1: empirical bias fix
        if (fe > g_last_enemy_fire) g_last_enemy_fire = fe;
    }
}

// Pick the dodge start tick t0 in {tick, tick+1, tick+2} so that the brake boundary
// B = 16*(t0+2) lands in the best window relative to the predicted P2 shot.
// Empirical (Python, 288 random games): delta = F - B in [-4..0] wins 92%, [1..6] 77%,
// <= -5 only 47%.
int pick_dodge_t0(int tick) {
    if (g_last_enemy_fire < -1e8) return tick + 1;  // never saw a P2 shot: default
    double fhat = g_last_enemy_fire + kRofFrames;
    while (fhat < double(tick * 16) - 12.0) fhat += kRofFrames;
    int best = tick + 1;
    double best_u = -1e9;
    for (int cand = tick; cand <= tick + 2; ++cand) {
        double dd = fhat - 16.0 * (cand + 2);
        double u = (dd >= -4.0 && dd <= 0.0) ? 3.0
                 : (dd >= 1.0 && dd <= 6.0) ? 2.0
                 : (dd >= 7.0) ? 1.5 : 1.0;
        u -= 0.001 * std::fabs(dd + 2.0);
        if (u > best_u) {
            best_u = u;
            best = cand;
        }
    }
    return best;
}

std::string find_cell_action(const std::vector<Value>& actions, const char* kind, int tx, int ty) {
    for (const Value& a : actions) {
        if (a["kind"].string() != kind) continue;
        if (a["x"].integer() == tx && a["y"].integer() == ty) return std::string(a["id"].string());
    }
    return {};
}

std::string pick_attack(const std::vector<Value>& actions) {
    for (const Value& a : actions)
        if (a["kind"].string() == "attack") return std::string(a["id"].string());
    return {};
}

// Pick a move action toward direction (vx,vy) with length nearest `want`.
constexpr bool kAttackMove = false;  // experiment: dodge with attack_move (fire while moving)

std::string pick_move(const std::vector<Value>& actions, int ux, int uy, int vx, int vy, int want) {
    if (vx == 0 && vy == 0) return {};
    const char* mk = kAttackMove ? "attack_move" : "move";
    std::string exact = find_cell_action(actions, mk, ux + vx * want, uy + vy * want);
    if (exact.empty() && kAttackMove) exact = find_cell_action(actions, "move", ux + vx * want, uy + vy * want);
    if (!exact.empty()) return exact;
    double norm = std::sqrt(double(vx * vx + vy * vy));
    double best = -1e18;
    std::string best_id;
    for (const Value& a : actions) {
        if (a["kind"].string() != mk) continue;
        double ax = a["x"].integer() - ux;
        double ay = a["y"].integer() - uy;
        double len = std::sqrt(ax * ax + ay * ay);
        if (len < 0.5) continue;
        double cosv = (ax * vx + ay * vy) / (len * norm);
        if (cosv < 0.7) continue;
        double score = cosv * 100.0 - std::fabs(len - want) * 3.0;
        if (score > best) {
            best = score;
            best_id = std::string(a["id"].string());
        }
    }
    return best_id;
}

struct Step {
    char kind;  // 'm' move, 'a' attack, 'w' wait
    int vx;
    int vy;
    int dist;
};

// ---- recipe variants (for tuning) ----
constexpr int kNVariant = 0;  // 0 = given N recipe; 1 = rotate-E (E3, NE3)
constexpr int kWVariant = 0;  // 0 = N3/NW3; 1 = S3/SW3
constexpr int kEVariant = 0;  // 0 = S3/SE3; 1 = N3/NE3

Step recipe_step(char dir, int rel) {
    if (rel >= 6) return {'a', 0, 0, 0};
    if (dir == 'N' && kNVariant == 0) {
        switch (rel) {
            case 0: return {'m', 1, -1, 5};   // NE 5
            case 1: return {'m', 1, -1, 5};   // NE 5
            case 2: return {'a', 0, 0, 0};
            case 3: return {'a', 0, 0, 0};
            case 4: return {'m', 0, -1, 5};   // N 5
            default: return {'m', 0, -1, 5};  // rel == 5 : N 5
        }
    }
    // E recipe (enemy east): move S3, wait, attack, attack, move SE3, wait, attack...
    int v1x = 0, v1y = 1, v2x = 1, v2y = 1, d = 3;
    if (dir == 'E') {
        if (kEVariant == 0) {
            v1x = 0; v1y = 1; v2x = 1; v2y = 1;
        } else {
            v1x = 0; v1y = -1; v2x = 1; v2y = -1;
        }
    } else if (dir == 'S') {
        v1x = -1; v1y = 0; v2x = -1; v2y = 1;
    } else if (dir == 'W') {
        if (kWVariant == 0) {
            v1x = 0; v1y = -1; v2x = -1; v2y = -1;
        } else {
            v1x = 0; v1y = 1; v2x = -1; v2y = 1;
        }
    } else {  // dir == 'N', rotate-E counterclockwise: E3, NE3
        v1x = 1; v1y = 0; v2x = 1; v2y = -1;
    }
    switch (rel) {
        case 0: return {'m', v1x, v1y, d};
        case 1: return {'w', 0, 0, 0};
        case 2: return {'a', 0, 0, 0};
        case 3: return {'a', 0, 0, 0};
        case 4: return {'m', v2x, v2y, d};
        default: return {'w', 0, 0, 0};  // rel == 5
    }
}

int step_len(int have) {
    if (have >= 5) return 5;
    if (have >= 3) return 3;
    if (have >= 1) return 1;
    return 0;
}

std::vector<std::string> decide(const Value& view) {
    const auto& units = view["units"].array();
    const auto& enemies = view["enemies"].array();
    const auto& actions = view["actions"].array();
    if (units.empty() || enemies.empty() || actions.empty()) return {};

    int tick = (int)view["tick"].integer();
    int ux = units[0]["x"].integer();
    int uy = units[0]["y"].integer();
    int hp = (int)units[0]["health"].integer();
    int ex = enemies[0]["x"].integer();
    int ey = enemies[0]["y"].integer();
    int dx = ex - ux;
    int dy = ey - uy;
    int adx = std::abs(dx);
    int ady = std::abs(dy);
    int d2 = dx * dx + dy * dy;

    observe_enemy_shells(view, tick * 16, ux, uy, ex, ey);

    bool low = hp < 50;

    if (!low) {
        // ---- Phase 1: full HP ----
        if (adx == 0 || ady == 0) {
            // Face-to-face already: always go on the offensive. When out of range the
            // attack order also lets P1 advance and start firing as soon as it enters
            // range, instead of waiting in guard and giving P2 free hits.
            std::string a = pick_attack(actions);
            if (!a.empty()) return {a};
            return {};
        }
        // Not aligned: close the smaller coordinate difference along that axis.
        int vx = 0, vy = 0, have = 0;
        if (adx <= ady) {
            vx = dx > 0 ? 1 : -1;
            have = adx;
        } else {
            vy = dy > 0 ? 1 : -1;
            have = ady;
        }
        int len = step_len(have);
        std::string m = pick_move(actions, ux, uy, vx, vy, len);
        if (!m.empty()) return {m};
        return {};
    }

    // ---- Phase 2: low HP dodge ----
    if (g_dodge_t0 < 0) {
        g_dodge_t0 = pick_dodge_t0(tick);
        g_dodge_dist = 0;
        if (ady == 0 && adx > 0) g_dodge_dir = dx > 0 ? 'E' : 'W';
        else if (adx == 0 && ady > 0) g_dodge_dir = dy > 0 ? 'S' : 'N';
        else g_dodge_dir = 0;
    }
    if (g_dodge_dir == 0) {
        std::string a = pick_attack(actions);
        if (!a.empty()) return {a};
        return {};
    }
    int rel = tick - g_dodge_t0;
    if (rel < 0) {
        std::string a = pick_attack(actions);
        if (!a.empty()) return {a};
        return {};
    }
    Step st = recipe_step(g_dodge_dir, rel);
    if (st.kind == 'a') {
        std::string a = pick_attack(actions);
        if (!a.empty()) return {a};
        return {};
    }
    if (st.kind == 'w') return {};
    std::string m = pick_move(actions, ux, uy, st.vx, st.vy, st.dist);
    if (!m.empty()) return {m};
    std::string a = pick_attack(actions);
    if (!a.empty()) return {a};
    return {};
}

}  // namespace

int main() {
    return ra_arena::run(decide, {"tank-duel", "0.1.0"});
}

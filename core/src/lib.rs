//! The A* search of `search()` in wire_anything/route.py, compiled. Same steps, same costs, same float operations
//! in the same order, and the same queue order (f, g, spot, direction), so it returns exactly the Python path.
use std::cmp::Ordering;
use std::collections::BinaryHeap;

use ndarray::ArrayView3;

pub type Spot = (i64, i64, i64); // (layer, i, j)

/// Bumped when the arguments change, so route.py can tell an old build apart.
pub const VERSION: i64 = 3;

// flags per spot, as in route.py
const FREE: u8 = 1;
const OVER: u8 = 4;
const NEAR: u8 = 8;
const PULL: u8 = 16;
const CROSS: u8 = 32;

#[derive(PartialEq)]
struct Item(f64, f64, Spot, usize); // f, g, spot, direction: compared like the Python tuple

impl Eq for Item {}

impl Ord for Item {
    fn cmp(&self, o: &Self) -> Ordering {
        // reversed: BinaryHeap pops the largest, heapq the smallest
        (o.0.total_cmp(&self.0)).then(o.1.total_cmp(&self.1)).then(o.2.cmp(&self.2)).then(o.3.cmp(&self.3))
    }
}

impl PartialOrd for Item {
    fn partial_cmp(&self, o: &Self) -> Option<Ordering> {
        Some(self.cmp(o))
    }
}

/// The cheapest path from `sa` to `sb` as spots (layer, i, j), and its cost; None when there is no way.
/// `flags`: [layer, i, j], see FREE... `ea`/`eb`: exit directions (index into `dirs`), -1 for any. `steps`: each
/// direction's step in mm. `turns`: (turn, cost) in the order of `Router.turn_cost`. The rest as in route.py's
/// `search()`. A state is a spot and a heading: one of `dirs` across, or up (nd) or down (nd + 1).
#[allow(clippy::too_many_arguments)]
pub fn search(
    flags: ArrayView3<u8>,
    extra: ArrayView3<f32>,
    sa: Spot,
    sb: Spot,
    ea: i64,
    eb: i64,
    dirs: &[(i64, i64)],
    steps: &[f64],
    turns: &[(i64, f64)],
    step: f64,
    over_f: f64,
    hug: f64,
    bundle: f64,
    cross: f64,
    high: f64,
    climb: f64,
    zbend: f64,
    weight: f64,
    dz: f64,
) -> Option<(Vec<Spot>, f64)> {
    let sh = flags.shape();
    let (nk, nx, ny) = (sh[0] as i64, sh[1] as i64, sh[2] as i64);
    let nd = dirs.len();
    let half = nd / 2;
    let (up, down) = (nd, nd + 1);
    let nh = nd + 2; // headings
    let at = |v: Spot| [v.0 as usize, v.1 as usize, v.2 as usize];
    let ok = |v: Spot| {
        0 <= v.0 && v.0 < nk && 0 <= v.1 && v.1 < nx && 0 <= v.2 && v.2 < ny && flags[at(v)] & FREE != 0
    };
    let cheapest = hug.min(bundle).min(1.0); // Python min(hug, bundle, 1.0)
    let diag = 2f64.sqrt() - 1.0;
    let h = |v: Spot| {
        let (di, dj) = ((v.1 - sb.1).abs(), (v.2 - sb.2).abs());
        let d = if nd == 4 { (di + dj) as f64 } else { di.max(dj) as f64 + diag * di.min(dj) as f64 };
        (d * step * cheapest + (v.0 - sb.0).abs() as f64 * climb) * weight
    };

    // state (k, i, j, d) -> index; the goal is one extra state at the end
    let goal = (-1, -1, -1);
    let goal_state = (nk * nx * ny) as usize * nh;
    let idx = |v: Spot, d: usize| ((v.0 * nx + v.1) * ny + v.2) as usize * nh + d;
    let mut dist = vec![f64::INFINITY; goal_state + 1];
    let mut prev = vec![usize::MAX; goal_state + 1];
    let mut q = BinaryHeap::new();
    let starts: Vec<usize> = if ea >= 0 { vec![ea as usize] } else { (0..nh).collect() };
    for d in starts {
        dist[idx(sa, d)] = 0.0;
        q.push(Item(h(sa), 0.0, sa, d));
    }
    let mut moves: Vec<(usize, f64)> = Vec::with_capacity(nd);
    let mut found = false;
    while let Some(Item(_, g, u, d)) = q.pop() {
        if u == goal {
            found = true;
            break;
        }
        let su = idx(u, d);
        if g > dist[su] {
            continue;
        }
        let (k, i, j) = u;
        if u == sb {
            // arrive pointing back at the pad: bend there if needed
            let mut fin = f64::INFINITY;
            if eb < 0 {
                fin = g;
            } else if d >= nd {
                fin = g + zbend;
            } else {
                let want = (eb as usize + half) % nd;
                let t = ((d + nd - want) % nd).min((want + nd - d) % nd) as i64;
                if let Some(&(_, tc)) = turns.iter().find(|&&(tt, _)| tt == t) {
                    fin = g + tc;
                }
            }
            if fin < dist[goal_state] {
                dist[goal_state] = fin;
                prev[goal_state] = su;
                q.push(Item(fin, fin, goal, 0));
            }
        }
        moves.clear();
        if d >= nd {
            moves.extend((0..nd).map(|n| (n, zbend))); // going up or down: turn to any way across
        } else {
            moves.extend(turns.iter().map(|&(t, tc)| ((d as i64 + t).rem_euclid(nd as i64) as usize, tc)));
        }
        for &(nd_, tc) in &moves {
            let (di, dj) = dirs[nd_];
            let v = (k, i + di, j + dj);
            if !ok(v) {
                continue;
            }
            if di != 0 && dj != 0 && !(ok((k, i + di, j)) && ok((k, i, j + dj))) {
                continue; // no cutting a corner past something
            }
            let f = flags[at(v)];
            let mut mult = 1.0 + high * k as f64;
            if f & OVER != 0 {
                mult *= over_f;
            }
            if f & PULL != 0 {
                mult *= bundle;
            } else if f & NEAR != 0 {
                mult *= hug;
            }
            let ng = g + steps[nd_] * (mult + (if f & CROSS != 0 { cross } else { 0.0 }) + extra[at(v)] as f64) + tc;
            let sv = idx(v, nd_);
            if ng < dist[sv] {
                dist[sv] = ng;
                prev[sv] = su;
                q.push(Item(ng + h(v), ng, v, nd_));
            }
        }
        for (nd_, dk) in [(up, 1i64), (down, -1i64)] {
            if d == (if dk > 0 { down } else { up }) {
                continue; // no turning back on itself
            }
            let v = (k + dk, i, j);
            if !ok(v) {
                continue;
            }
            let ng = g + climb + (if d == nd_ { 0.0 } else { zbend }) + dz * extra[at(v)] as f64;
            let sv = idx(v, nd_);
            if ng < dist[sv] {
                dist[sv] = ng;
                prev[sv] = su;
                q.push(Item(ng + h(v), ng, v, nd_));
            }
        }
    }
    if !found {
        return None;
    }
    let mut out = Vec::new();
    let mut s = prev[goal_state];
    loop {
        let c = (s / nh) as i64;
        out.push((c / (nx * ny), c / ny % nx, c % ny));
        if prev[s] == usize::MAX {
            break;
        }
        s = prev[s];
    }
    out.reverse();
    Some((out, dist[goal_state]))
}

#[cfg(feature = "python")]
mod python;
#[cfg(target_arch = "wasm32")]
mod wasm;

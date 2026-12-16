//! The A* search of `Router.path()` in wire_anything/route.py, compiled. Same steps, same costs, same float operations
//! in the same order, and the same queue order (f, g, spot, direction), so it returns exactly the Python path.
use std::cmp::Ordering;
use std::collections::BinaryHeap;

use numpy::{PyReadonlyArray2, PyReadonlyArray3, PyReadonlyArray4};
use pyo3::prelude::*;

type Spot = (i64, i64, i64); // (level, i, j)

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

/// The cheapest path from `sa` to `sb` as spots (level, i, j), and its cost; None when there is no way.
/// Space arrays are [level, i, j] (`axis` [level, i, j, half]). `inside`/`floor`/`ceil`: as this wire sees them
/// (its own size). `stack`: other wires' thickness at each spot; a spot is open while it is at most `gap`.
/// `width`: about how far a crossing runs over another wire. `ea`/`eb`: exit directions (index into `dirs`), -1
/// for any. `steps`: each direction's step length in mm. `turns`: (turn, cost) in the order of `Router.turn_cost`.
/// `near_own`/`blocked`: [i, j] masks of the wire's own pads and its avoid + foreign keep-out spots. `pull`: spots
/// beside the wire's mates, where a step costs `bundle` times its length instead of `hug` times.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn path(
    inside: PyReadonlyArray3<bool>,
    over: PyReadonlyArray3<bool>,
    used: PyReadonlyArray3<i64>,
    stack: PyReadonlyArray3<f64>,
    gap: PyReadonlyArray3<f64>,
    near: PyReadonlyArray3<i64>,
    axis: PyReadonlyArray4<i64>,
    floor: PyReadonlyArray3<f64>,
    ceil: PyReadonlyArray3<f64>,
    near_own: PyReadonlyArray2<bool>,
    blocked: PyReadonlyArray2<bool>,
    pull: PyReadonlyArray3<bool>,
    sa: Spot,
    sb: Spot,
    ea: i64,
    eb: i64,
    dirs: Vec<(i64, i64)>,
    steps: Vec<f64>,
    turns: Vec<(i64, f64)>,
    step: f64,
    width: f64,
    over_part: Option<f64>,
    hug: f64,
    bundle: f64,
    along: f64,
    cross: f64,
    climb_cost: f64,
) -> Option<(Vec<Spot>, f64)> {
    let (inside, over, used, stack, gap, near, axis, floor, ceil, near_own, blocked, pull) = (
        inside.as_array(),
        over.as_array(),
        used.as_array(),
        stack.as_array(),
        gap.as_array(),
        near.as_array(),
        axis.as_array(),
        floor.as_array(),
        ceil.as_array(),
        near_own.as_array(),
        blocked.as_array(),
        pull.as_array(),
    );
    let sh = inside.shape();
    let (nl, nx, ny) = (sh[0] as i64, sh[1] as i64, sh[2] as i64);
    let nd = dirs.len();
    let half = nd / 2;
    let at = |v: Spot| [v.0 as usize, v.1 as usize, v.2 as usize];
    let col = |v: Spot| [v.1 as usize, v.2 as usize];
    let inb = |i: i64, j: i64| 0 <= i && i < nx && 0 <= j && j < ny;
    let ok = |v: Spot| {
        if !inb(v.1, v.2) {
            return false;
        }
        if near_own[col(v)] {
            return true;
        }
        let a = at(v);
        if !inside[a] || stack[a] > gap[a] || blocked[col(v)] {
            return false;
        }
        over_part.is_some() || !over[a]
    };
    // Router.onward: the levels of column (i, j) a wire at spot u can step to
    let onward = |u: Spot, i: i64, j: i64, out: &mut Vec<Spot>| {
        out.clear();
        if nl == 1 || !inb(i, j) {
            out.push((0, i, j));
            return;
        }
        let (iu, ju) = (i as usize, j as usize);
        if !inside[at(u)] {
            out.extend((0..nl).filter(|&m| inside[[m as usize, iu, ju]]).map(|m| (m, i, j)));
        } else {
            let (lo, hi) = (floor[at(u)], ceil[at(u)]);
            for m in 0..nl {
                let a = [m as usize, iu, ju];
                let (f, c) = (floor[a], ceil[a]);
                let top = if f > lo { f } else { lo }; // Python max(lo, f)
                let bot = if c < hi { c } else { hi }; // Python min(hi, c)
                if inside[a] && top <= bot + 1e-6 {
                    out.push((m, i, j));
                }
            }
        }
        // a column closed at every height (passable only by the wire's own pad); never past a part between levels
        if out.is_empty() && !(0..nl).any(|m| inside[[m as usize, iu, ju]]) {
            out.push((u.0, i, j));
        }
    };
    let over_mult = match over_part {
        Some(x) if x != 0.0 => x, // `o["over_part"] or 1.0`
        _ => 1.0,
    };
    let cheapest = hug.min(bundle).min(1.0); // Python min(hug, bundle, 1.0)
    let diag = 2f64.sqrt() - 1.0;
    let h = |v: Spot| {
        let (di, dj) = ((v.1 - sb.1).abs(), (v.2 - sb.2).abs());
        let d = if nd == 4 { (di + dj) as f64 } else { di.max(dj) as f64 + diag * di.min(dj) as f64 };
        d * step * cheapest
    };

    // state (k, i, j, d) -> index; the goal is one extra state at the end
    let goal = (-1, -1, -1);
    let goal_state = (nl * nx * ny) as usize * nd;
    let idx = |v: Spot, d: usize| ((v.0 * nx + v.1) * ny + v.2) as usize * nd + d;
    let mut dist = vec![f64::INFINITY; goal_state + 1];
    let mut prev = vec![usize::MAX; goal_state + 1];
    let mut q = BinaryHeap::new();
    let starts: Vec<usize> = if ea >= 0 { vec![ea as usize] } else { (0..nd).collect() };
    for d in starts {
        dist[idx(sa, d)] = 0.0;
        q.push(Item(h(sa), 0.0, sa, d));
    }
    let (mut next, mut corner) = (Vec::new(), Vec::new());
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
        if u == sb {
            let want = if eb >= 0 { (eb as usize + half) % nd } else { d };
            let t = ((d + nd - want) % nd).min((want + nd - d) % nd) as i64;
            if let Some(&(_, tc)) = turns.iter().find(|&&(k, _)| k == t) {
                let fin = g + tc;
                if fin < dist[goal_state] {
                    dist[goal_state] = fin;
                    prev[goal_state] = su;
                    q.push(Item(fin, fin, goal, 0));
                }
            }
        }
        for &(t, tc) in &turns {
            let nd_ = (d as i64 + t).rem_euclid(nd as i64) as usize;
            let (di, dj) = dirs[nd_];
            onward(u, u.1 + di, u.2 + dj, &mut next);
            let mut corners_clear = None; // the corner check is the same for every v: work it out once
            for &v in &next {
                if !ok(v) {
                    continue;
                }
                if di != 0 && dj != 0 {
                    let clear = *corners_clear.get_or_insert_with(|| {
                        onward(u, u.1 + di, u.2, &mut corner);
                        corner.iter().any(|&c| ok(c)) && {
                            onward(u, u.1, u.2 + dj, &mut corner);
                            corner.iter().any(|&c| ok(c))
                        }
                    });
                    if !clear {
                        continue; // no cutting a corner past something
                    }
                }
                // Router.relax
                let a = at(v);
                let own = near_own[col(v)];
                let stp = steps[nd_];
                let mut mult = 1.0;
                if over[a] && !own {
                    mult *= over_mult;
                }
                let extra;
                if used[a] != 0 && !own {
                    let al = axis[[a[0], a[1], a[2], nd_ % half]];
                    extra = along * al as f64 + cross * (used[a] - al) as f64 * stp / width;
                } else {
                    extra = 0.0;
                    if pull[a] {
                        mult *= bundle;
                    } else if near[a] != 0 {
                        mult *= hug;
                    }
                }
                let (fv, fu) = (floor[a], floor[at(u)]);
                let climb = if fv.is_finite() && fu.is_finite() { (fv - fu).abs() } else { 0.0 };
                let ng = g + stp * mult + extra + tc + climb_cost * climb;
                let sv = idx(v, nd_);
                if ng < dist[sv] {
                    dist[sv] = ng;
                    prev[sv] = su;
                    q.push(Item(ng + h(v), ng, v, nd_));
                }
            }
        }
    }
    if !found {
        return None;
    }
    let mut out = Vec::new();
    let mut s = prev[goal_state];
    loop {
        let c = (s / nd) as i64;
        out.push((c / (nx * ny), c / ny % nx, c % ny));
        if prev[s] == usize::MAX {
            break;
        }
        s = prev[s];
    }
    out.reverse();
    Some((out, dist[goal_state]))
}

#[pymodule]
fn wire_anything_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(path, m)?)
}

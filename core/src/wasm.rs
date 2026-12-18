//! The browser build (wasm32-unknown-unknown): the same search behind a plain C interface, so the page's Python
//! (Pyodide) can call it through JavaScript. The caller copies the router's arrays into memory from `alloc`, calls
//! `path`, then reads the result from `result_ptr`/`result_len`. Arrays keep numpy's C order and types: bool as one
//! byte (0 or 1), i64, f64. Scalars that numpy lists hold (dirs, steps, turns) come as flat arrays.
use std::slice;

use ndarray::ArrayView3;

use crate::search;

static mut RESULT: Vec<f64> = Vec::new(); // the path as layer, i, j triples, then its cost

/// n bytes, 8-byte aligned (the arrays hold i64 and f64).
#[no_mangle]
pub extern "C" fn alloc(n: usize) -> *mut u8 {
    let mut v = Vec::<u64>::with_capacity(n.div_ceil(8).max(1));
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p as *mut u8
}

#[no_mangle]
pub unsafe extern "C" fn dealloc(p: *mut u8, n: usize) {
    drop(Vec::from_raw_parts(p as *mut u64, 0, n.div_ceil(8).max(1)));
}

/// ea, eb are i32 so JavaScript can pass plain numbers (an i64 would need a BigInt).
/// 1 when a path was found (read it with result_ptr/result_len), 0 when there is no way.
/// `flags`: the wire's flags, one byte per spot [layer, i, j]. `extra`: f32 per spot, the same shape. `sa`/`sb`: layer, i, j.
/// `dirs`: 2 per direction. `turns`: turn and cost pairs, as f64.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn path(
    flags: *const u8,
    extra: *const f32,
    nk: usize, nx: usize, ny: usize,
    sa: *const i64, sb: *const i64, ea: i32, eb: i32,
    dirs: *const i64, nd: usize, steps: *const f64, turns: *const f64, nturns: usize,
    step: f64, over_f: f64, hug: f64, bundle: f64, cross: f64, high: f64, climb: f64, zbend: f64, weight: f64, dz: f64,
) -> i32 {
    let flags = ArrayView3::from_shape((nk, nx, ny), slice::from_raw_parts(flags, nk * nx * ny)).unwrap();
    let extra = ArrayView3::from_shape((nk, nx, ny), slice::from_raw_parts(extra, nk * nx * ny)).unwrap();
    let d = slice::from_raw_parts(dirs, 2 * nd);
    let dirs: Vec<(i64, i64)> = (0..nd).map(|k| (d[2 * k], d[2 * k + 1])).collect();
    let t = slice::from_raw_parts(turns, 2 * nturns);
    let turns: Vec<(i64, f64)> = (0..nturns).map(|k| (t[2 * k] as i64, t[2 * k + 1])).collect();
    let spot = |p: *const i64| {
        let s = slice::from_raw_parts(p, 3);
        (s[0], s[1], s[2])
    };
    let found = search(
        flags, extra, spot(sa), spot(sb), ea as i64, eb as i64, &dirs, slice::from_raw_parts(steps, nd), &turns,
        step, over_f, hug, bundle, cross, high, climb, zbend, weight, dz,
    );
    let out = &mut *std::ptr::addr_of_mut!(RESULT);
    out.clear();
    match found {
        Some((spots, cost)) => {
            for (l, i, j) in spots {
                out.extend([l as f64, i as f64, j as f64]);
            }
            out.push(cost);
            1
        }
        None => 0,
    }
}

#[no_mangle]
pub extern "C" fn result_ptr() -> *const f64 {
    unsafe { (*std::ptr::addr_of!(RESULT)).as_ptr() }
}

#[no_mangle]
pub extern "C" fn result_len() -> usize {
    unsafe { (*std::ptr::addr_of!(RESULT)).len() }
}

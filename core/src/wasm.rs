//! The browser build (wasm32-unknown-unknown): the same search behind a plain C interface, so the page's Python
//! (Pyodide) can call it through JavaScript. The caller copies the router's arrays into memory from `alloc`, calls
//! `path`, then reads the result from `result_ptr`/`result_len`. Arrays keep numpy's C order and types: bool as one
//! byte (0 or 1), i64, f64. Scalars that numpy lists hold (dirs, steps, turns) come as flat arrays.
use std::slice;

use ndarray::{ArrayView2, ArrayView3, ArrayView4};

use crate::search;

static mut RESULT: Vec<f64> = Vec::new(); // the path as level, i, j triples, then its cost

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
/// `arrays`: 12 pointers, in the order of `search`'s array arguments. `sa`/`sb`: level, i, j.
/// `dirs`: 2 per direction. `turns`: turn and cost pairs, as f64. `over_part` < 0 means None.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn path(
    arrays: *const usize,
    nl: usize, nx: usize, ny: usize,
    sa: *const i64, sb: *const i64, ea: i32, eb: i32,
    dirs: *const i64, nd: usize, steps: *const f64, turns: *const f64, nturns: usize,
    step: f64, width: f64, over_part: f64, hug: f64, bundle: f64, along: f64, cross: f64, climb_cost: f64,
) -> i32 {
    let a = slice::from_raw_parts(arrays, 12);
    let n3 = nl * nx * ny;
    let v3b = |k: usize| ArrayView3::from_shape((nl, nx, ny), slice::from_raw_parts(a[k] as *const bool, n3)).unwrap();
    let v3i = |k: usize| ArrayView3::from_shape((nl, nx, ny), slice::from_raw_parts(a[k] as *const i64, n3)).unwrap();
    let v3f = |k: usize| ArrayView3::from_shape((nl, nx, ny), slice::from_raw_parts(a[k] as *const f64, n3)).unwrap();
    let v2b = |k: usize| ArrayView2::from_shape((nx, ny), slice::from_raw_parts(a[k] as *const bool, nx * ny)).unwrap();
    let axis = ArrayView4::from_shape((nl, nx, ny, nd / 2), slice::from_raw_parts(a[6] as *const i64, n3 * (nd / 2))).unwrap();
    let d = slice::from_raw_parts(dirs, 2 * nd);
    let dirs: Vec<(i64, i64)> = (0..nd).map(|k| (d[2 * k], d[2 * k + 1])).collect();
    let t = slice::from_raw_parts(turns, 2 * nturns);
    let turns: Vec<(i64, f64)> = (0..nturns).map(|k| (t[2 * k] as i64, t[2 * k + 1])).collect();
    let spot = |p: *const i64| {
        let s = slice::from_raw_parts(p, 3);
        (s[0], s[1], s[2])
    };
    let found = search(
        v3b(0), v3b(1), v3i(2), v3f(3), v3f(4), v3i(5), axis, v3f(7), v3f(8), v2b(9), v2b(10), v3b(11),
        spot(sa), spot(sb), ea as i64, eb as i64, &dirs, slice::from_raw_parts(steps, nd), &turns,
        step, width, if over_part < 0.0 { None } else { Some(over_part) }, hug, bundle, along, cross, climb_cost,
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

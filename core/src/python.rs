//! The Python module: wire_anything_core.path, called by Router.path() with the router's numpy arrays.
use numpy::{PyReadonlyArray2, PyReadonlyArray3, PyReadonlyArray4};
use pyo3::prelude::*;

use crate::{search, Spot};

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
    search(
        inside.as_array(), over.as_array(), used.as_array(), stack.as_array(), gap.as_array(), near.as_array(),
        axis.as_array(), floor.as_array(), ceil.as_array(), near_own.as_array(), blocked.as_array(), pull.as_array(),
        sa, sb, ea, eb, &dirs, &steps, &turns, step, width, over_part, hug, bundle, along, cross, climb_cost,
    )
}

#[pymodule]
fn wire_anything_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(path, m)?)
}

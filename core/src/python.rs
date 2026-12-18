//! The Python module: wire_anything_core.path, called by Router.path() with the wire's flags.
use numpy::PyReadonlyArray3;
use pyo3::prelude::*;

use crate::{search, Spot, VERSION};

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn path(
    flags: PyReadonlyArray3<u8>,
    extra: PyReadonlyArray3<f32>,
    sa: Spot,
    sb: Spot,
    ea: i64,
    eb: i64,
    dirs: Vec<(i64, i64)>,
    steps: Vec<f64>,
    turns: Vec<(i64, f64)>,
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
    search(flags.as_array(), extra.as_array(), sa, sb, ea, eb, &dirs, &steps, &turns, step, over_f, hug, bundle, cross, high, climb, zbend, weight, dz)
}

#[pymodule]
fn wire_anything_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("VERSION", VERSION)?;
    m.add_function(wrap_pyfunction!(path, m)?)
}

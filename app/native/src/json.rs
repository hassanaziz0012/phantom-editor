//! Short ways to read JSON whose fields may be missing.
use serde_json::Value;
pub trait J {
    fn s(&self, k: &str) -> &str;              // "" when missing
    fn f(&self, k: &str) -> Option<f64>;
    fn i(&self, k: &str) -> i64;
    fn b(&self, k: &str) -> bool;              // as JavaScript sees it: "", 0 and null are false
    fn a(&self, k: &str) -> &[Value];
    fn text(&self) -> &str;
    fn truthy(&self) -> bool;
}
impl J for Value {
    fn s(&self, k: &str) -> &str { self[k].as_str().unwrap_or("") }
    fn f(&self, k: &str) -> Option<f64> { self[k].as_f64() }
    fn i(&self, k: &str) -> i64 { self[k].as_f64().unwrap_or(0.) as i64 }
    fn b(&self, k: &str) -> bool { self[k].truthy() }
    fn a(&self, k: &str) -> &[Value] { self[k].as_array().map_or(&[], |v| v) }
    fn text(&self) -> &str { self.as_str().unwrap_or("") }
    fn truthy(&self) -> bool { match self { Value::Null => false, Value::Bool(b) => *b, Value::Number(n) => n.as_f64() != Some(0.), Value::String(s) => !s.is_empty(), _ => true } }
}
pub fn or<'a>(a: &'a str, b: &'a str) -> &'a str { if a.is_empty() { b } else { a } }

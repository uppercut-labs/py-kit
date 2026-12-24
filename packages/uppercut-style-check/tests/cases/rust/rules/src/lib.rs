use std::collections::*; // expect: RS028
use std::sync::prelude::*;
use std::sync::Mutex;

pub type PlayerId = String; // expect: RS008
pub struct RoomName(pub String); // expect: RS008
pub struct ValidatedName(String);
type Lookup = HashMap<String, u32>;

pub enum Phase {
    Queued,
    Running,
    done, // expect: RS030
}

pub struct HTTPSource; // expect: RS030
pub struct HttpSource;
pub struct StoreImpl; // expect: RS030
pub struct TaskManager; // review: RS004
pub trait IStore {} // expect: RS030
pub type WPARAM = usize;

unsafe extern "system" {
    fn GetModuleHandleW(name: *const u16) -> isize;
}

pub extern "C" fn DllRegister() -> i32 {
    0
}

pub const retryLimit: u32 = 3; // expect: RS030
pub static mut COUNT: u32 = 0; // expect: RS020

struct Handle(*mut u8);
unsafe impl Send for Handle {} // expect: RS020
// SAFETY: the pointer is only read, and it outlives every thread.
unsafe impl Sync for Handle {}

pub fn label(phase: &Phase) -> &'static str {
    match phase {
        Phase::Queued => "Queued",
        Phase::Running => "Running",
        _ => "Other", // expect: RS006
    }
}

pub fn kind(error: &std::io::Error) -> u8 {
    match error.kind() {
        std::io::ErrorKind::NotFound => 1,
        _ => 0,
    }
}

pub fn reset(count: &mut u32) { // expect: RS001
    *count = 0;
}

pub fn runFast() -> () {} // expect: RS030

pub fn total(values: &[u32]) -> u64 {
    let sum = values.iter().sum::<u32>(); // expect: RS001
    let add = |left: u32| -> u32 { left + 1 };
    let (first, second) = (add(1), add(2));
    let Some(last) = values.last() else {
        return 0;
    };
    let wide: u64 = sum as u64; // expect: RS015
    // The count is at most three, so it fits.
    let small: u8 = (first + second + last) as u8;
    wide + u64::from(small)
}

pub fn names(values: &[Option<String>]) -> Vec<String> {
    values
        .iter()
        .map(|value| value.clone()) // expect: RS010
        .map(|value: Option<String>| value) // expect: RS010
        .map(|value: Option<String>| -> String {
            value
                .unwrap() // expect: RS017
        })
        .collect()
}

pub fn load(raw: &str) -> Result<u32, String> { // expect: RS016
    raw.parse::<u32>().map_err(|error: std::num::ParseIntError| -> String { error.to_string() })
}

pub fn open() -> Result<(), Box<dyn std::error::Error>> { // expect: RS016
    Ok(())
}

pub fn push(shared: &Mutex<Vec<u32>>) -> () {
    shared.lock().unwrap().push(1); // expect: RS023
    let first: u32 = shared.lock().expect("no holder panics").len().try_into().unwrap_or(0); // expect: RS023
    if first == 0 {
        panic!("empty"); // review: RS017
    }
    todo!() // expect: RS017
}

pub fn start() -> () {
    std::thread::spawn(|| -> () {}); // expect: RS021
    let handle: std::thread::JoinHandle<()> = std::thread::spawn(|| -> () {});
    drop(handle);
}

pub fn read(pointer: *const u8) -> u8 {
    unsafe { *pointer } // expect: RS026
}

pub fn read_checked(pointer: &u8) -> u8 {
    // SAFETY: a reference is always valid to read.
    let value: u8 = unsafe { *std::ptr::from_ref(pointer) };
    let first: Option<u8> = Some(value);
    first.expect("set on the line above") // review: RS017
}

pub unsafe fn raw(pointer: *const u8) -> u8 { // expect: RS026
    // SAFETY: the caller promises a valid pointer.
    unsafe { *pointer }
}

/// Reads one byte.
///
/// # Safety
/// The pointer must be valid.
pub unsafe fn raw_documented(pointer: *const u8) -> u8 {
    // SAFETY: the caller promises a valid pointer.
    unsafe { *pointer }
}

pub fn bits(value: f32) -> u32 {
    // SAFETY: both types are four bytes.
    unsafe { std::mem::transmute(value) } // review: RS025
}

#[allow(dead_code)] // expect: RS034
fn unused() -> () {}

#[expect(dead_code, reason = "kept for the plugin interface")]
fn kept() -> () {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn labels() -> () {
        assert_eq!(names(&[Some(String::from("a"))]).first().unwrap(), "a");
    }
}

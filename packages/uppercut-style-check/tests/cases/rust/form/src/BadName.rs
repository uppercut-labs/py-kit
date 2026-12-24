// expect: RS029
fn main() -> () {
	println!("hi"); // expect: RS031
    let long: &str = "a literal may run past the limit because nothing can break it without changing the text here";
    let sum: u32 = first_value_of_the_table + second_value_of_the_table + third_value_of_the_table + fourth_value; // expect: RS031
}

import { Reader, type Writer, makeReader } from "./io"; // expect: D023
import type { Format } from "./format";
import * as shapes from "./shapes"; // expect: D023
import { Base } from "./base";
import { config } from "./config";

export * from "./io"; // expect: D023
export { makeReader } from "./io";
export * as format from "./format";
export type { Format };

export function read(writer: Writer): Reader {
  return makeReader(writer);
}
export function draw(shape: shapes.Shape, options: typeof config): string {
  return String(shape) + String(config === options);
}
export class Label extends Base {}
export default function label(): string { // expect: D023
  return "a";
}

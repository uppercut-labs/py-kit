import { readFile } from "node:fs";

type playerState = { readonly name: string }; // expect: D024
type TPlayer = { readonly name: string }; // expect: D024
interface IPlayer { play(): void } // expect: D024
type HTTPClient = { readonly url: string }; // expect: D024
type HttpClient = { readonly url: string; readonly user_id: string };
type TshirtSize = "small" | "large";

const MAX_LIVES: number = 3;
const user_name: string = "a"; // expect: D024
const apiURL: string = "/"; // expect: D024
const budgetMB: number = 4;
const originXY: readonly [0, 0] = [0, 0];
function parse_row(rowID: string): string { // expect: D024
  const LIMIT: number = 2; // expect: D024
  const X: number = 1;
  return rowID.slice(LIMIT, X);
}
function post(user_code: string): string {
  return JSON.stringify({ user_code });
}
const { user_id }: HttpClient = { url: "/", user_id: "a" };

const loading: boolean = false;
const selection: boolean = false; // review: D024
type Notify = (value: boolean) => void;

// @ts-ignore // expect: D025
readFile("a");
// @ts-expect-error the published types miss this overload
readFile("a");
// The published types miss this overload.
// @ts-expect-error
readFile("a");
/* eslint-disable */ // expect: D025
// eslint-disable-next-line no-console // expect: D025
console.log("a");
// eslint-disable-next-line no-console -- the terminal is this tool's screen
console.log("a");

const cheer: string = "Done 🎉"; // expect: D026
const escaped: string = `Done \u{1F389}`; // expect: D026
// A comment may show 🎉 to explain what is refused.
const arrow: string = "Next";
export type { HTTPClient, IPlayer, Notify, TPlayer, TshirtSize, playerState };
export { MAX_LIVES, apiURL, arrow, budgetMB, cheer, escaped, loading, originXY, parse_row, post, selection, user_id, user_name };

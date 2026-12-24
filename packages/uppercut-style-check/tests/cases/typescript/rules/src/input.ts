type Reply = { readonly text: string };
type JsonValue = string | number | boolean | null;
declare function legacy(): any;

function isReply(value: unknown): Reply | null { // expect: D011
  return null;
}
function isReady(value: unknown): value is Reply {
  return true;
}
async function isOpen(): Promise<boolean> {
  return true;
}
function parseReply(value: string): Reply | null { // expect: D011
  return null;
}
function parseAge(value: string): number {
  return Number(value);
}
function parseHeader(value: string | null): Reply | null {
  return null;
}
function parseFlag(flags: Map<string, string>): number | undefined {
  return undefined;
}

let loose: any = 1; // expect: D012
let nested: Record<string, any> = {}; // expect: D012
function wrap<F extends (...input: any[]) => any>(run: F, again: F): F {
  return run;
}
const hoped: Reply = JSON.parse("{}"); // expect: D012
const cast: unknown = JSON.parse("{}") as Reply; // expect: D012
const raw: unknown = JSON.parse("{}");
const value: JsonValue = JSON.parse("{}");
const cloned: Reply = JSON.parse(JSON.stringify(hoped));
function load(text: string): Reply {
  return JSON.parse(text); // expect: D012
}
async function fetched(response: Response): Promise<Reply> {
  const body: unknown = await response.json();
  const early: Reply = await response.json(); // expect: D012
  return response.json(); // expect: D012
}
async function kept(response: Response): Promise<unknown> {
  return response.json();
}

const silenced: Reply = raw as any; // expect: D013
const doubled: Reply = raw as unknown as Reply; // expect: D013
// The vendor's types leave out this field.
const explained: Reply = raw as unknown as Reply; // review: D013
const asserted: Reply = raw as Reply; // review: D013
const exact: "a" = "a" as const;
const first: string = ["a"][0]!; // expect: D017
const isMissing: boolean = !raw;
export { asserted, cast, cloned, doubled, exact, explained, fetched, first, isMissing, isOpen, isReady, isReply, kept, legacy, load };
export { loose, nested, parseAge, parseFlag, parseHeader, parseReply, silenced, value, wrap };

type Player = { health: number; readonly bag: { size: number } };
declare function makePlayer(): Player;
declare const router: { push(path: string): void };

const player: Player = makePlayer(); // expect: D002
player.health = 2;
let other: Player = makePlayer();
other.health = 3;

const deep: Player = makePlayer(); // expect: D002
deep.bag.size += 1;
const counter: { value: number } = { value: 0 }; // expect: D002
counter.value++;
const cache: Record<string, string> = {}; // expect: D002
delete cache["a"];
const lines: string[] = []; // expect: D002
lines.push("a");
const seen: Set<string> = new Set(); // expect: D002
seen.add("a");
const pair: number[] = [1, 2]; // expect: D002
[pair[0], pair[1]] = [2, 1];
const merged: Partial<Player> = {}; // expect: D002
Object.assign(merged, { health: 1 });
for (const each of [makePlayer()]) { // expect: D002
  each.health = 1;
}

const history: typeof router = router;
history.push("/next");
const fixed: readonly string[] = ["a"];
const sorted: readonly string[] = fixed.toSorted();
const shadowed: Player = makePlayer();
function heal(shadowed: Player): void {
  shadowed.health = 100;
}
function reset(): void {
  let shadowed: Player = makePlayer();
  shadowed.health = 0;
}
const openCart: Cart | undefined = Array.from(carts).find(isOpen);
openCart?.push("apple");
const openCarts: Carts = Array.from(carts).filter(isOpen); // expect: D002
openCarts.push(emptyCart);
const copy: Player = { ...player, health: 1 };
export { copy, heal, reset, shadowed, sorted };

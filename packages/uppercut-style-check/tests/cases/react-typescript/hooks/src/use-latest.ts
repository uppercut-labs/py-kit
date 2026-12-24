import { useRef } from "react";
import type { RefObject } from "react";

export function useLatest(value: string): RefObject<string> {
  const latest: RefObject<string> = useRef(value);
  latest.current = value; // expect: RX021
  return latest;
}
export function readOnce(url: string): Promise<Response> {
  return fetch(url);
}

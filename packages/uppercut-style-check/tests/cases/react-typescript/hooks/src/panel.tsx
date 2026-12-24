import { useEffect, useRef, useState } from "react";
import type { Dispatch, ReactElement, RefObject, SetStateAction } from "react";

type Row = { readonly id: string };
type PanelProps = { readonly url: string; readonly rows: readonly Row[] };

export function Panel({ url, rows }: PanelProps): ReactElement {
  const [items, setItems]: [string[], Dispatch<SetStateAction<string[]>>] = useState<string[]>([]);
  const [filter, setFilter]: [{ text: string }, Dispatch<SetStateAction<{ text: string }>>] = useState({ text: "" });
  const [isLoading, setIsLoading]: [boolean, Dispatch<SetStateAction<boolean>>] = useState(false); // review: RX008
  const [error, setError]: [string, Dispatch<SetStateAction<string>>] = useState("");
  const [count, setCount]: [number, Dispatch<SetStateAction<number>>] = useState(0);
  const latest: RefObject<string> = useRef(url);
  const lazy: RefObject<Map<string, string> | null> = useRef<Map<string, string> | null>(null);

  items.push("a"); // expect: RX007
  filter.text = "b"; // expect: RX007
  latest.current = url; // expect: RX021
  if (lazy.current === null) {
    lazy.current = new Map();
  }
  fetch(url).catch(String); // expect: RX016
  localStorage.setItem("url", url); // expect: RX016
  window.addEventListener("online", String); // expect: RX016
  const saved: string | null = localStorage.getItem("url");

  useEffect((): void => { // review: RX010
    setCount(rows.length);
  }, [rows]);
  useEffect((): void => {
    setIsLoading(false);
  }, []);
  useEffect(async (): Promise<void> => { // expect: RX018
    await fetch(url);
  }, [url]);
  useEffect((): (() => void) => {
    latest.current = url;
    window.addEventListener("online", String);
    return (): void => window.removeEventListener("online", String);
    // eslint-disable-next-line react-hooks/exhaustive-deps // expect: RX018
  }, []);

  function save(): void {
    localStorage.setItem("url", url);
    fetch(url).catch(String);
    setItems((current: string[]): string[] => [...current, "a"]);
    setCount((current: number): number => {
      setError(""); // expect: RX020
      setTimeout(String, 10); // expect: RX020
      return current + 1;
    });
    setFilter({ text: "" });
  }
  return <button onClick={save}>{`${items.length} ${isLoading} ${error} ${count} ${saved}`}</button>;
}

export async function ServerPanel({ url }: PanelProps): Promise<ReactElement> {
  const response: Response = await fetch(url);
  return <p>{response.status}</p>;
}

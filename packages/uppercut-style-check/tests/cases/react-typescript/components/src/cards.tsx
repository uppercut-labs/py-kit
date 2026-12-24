import type { FC, ReactElement, ReactNode } from "react";

type Card = { readonly id: string; readonly title: string };
type CardProps = { readonly card: Card; readonly children?: ReactNode };
type OpenProps = { // expect: RX003
  readonly title: string;
  onOpen: () => void;
};
type SealedProps = { title: string };
const STEPS: readonly string[] = ["one", "two"];

export const Legacy: FC<CardProps> = ({ card }: CardProps): ReactElement => <p>{card.title}</p>; // expect: RX002
export function Element({ card }: CardProps): JSX.Element { // expect: RX002
  return <p>{card.title}</p>;
}
export function Sealed({ title }: Readonly<SealedProps>): ReactElement {
  return <p>{title}</p>;
}

export function List({ cards, onOpen }: { readonly cards: readonly Card[]; readonly onOpen: () => void }): ReactElement {
  function Row({ card }: CardProps): ReactElement { // expect: RX013
    return <li>{card.title}</li>;
  }
  function renderRow(card: Card): ReactElement {
    return <li key={card.id}>{card.title}</li>;
  }
  return (
    <ul>
      {Sealed({ title: "a" })} {/* expect: RX013 */}
      {cards.map(renderRow)}
      {cards.map((card: Card): ReactElement => <Row key={Math.random()} card={card} />)} {/* expect: RX022 */}
      {cards.map((card: Card, index: number): ReactElement => <Row key={index} card={card} />)} {/* review: RX022 */}
      {cards.map((card: Card, index: number): ReactElement => <Row key={`${card.id}-${index}`} card={card} />)}
      {STEPS.map((step: string, index: number): ReactElement => <li key={index}>{step}</li>)}
      {Array.from({ length: 3 }, (_: unknown, index: number): ReactElement => <li key={index} />)}
      <li onClick={onOpen}>Open</li> {/* expect: RX024 */}
      <li role="option" onClick={onOpen}>Open</li>
      <a onClick={onOpen}>Open</a> {/* expect: RX024 */}
      <a href="/cards" onClick={onOpen}>Open</a>
      <div onClick={(event: React.MouseEvent): void => event.stopPropagation()}>Kept open</div>
      <div aria-hidden="true" onClick={onOpen} />
      <button onClick={onOpen}>Open 🎉</button> {/* expect: RX034 */}
      <p>&#x1F389; Done</p> {/* expect: RX034 */}
    </ul>
  );
}
export type { OpenProps };

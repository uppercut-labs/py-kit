class FakeSocket {
  close(): void {}
}
const shown: string = "🎉";
const socket: WebSocket = new FakeSocket() as WebSocket;
export { shown, socket };

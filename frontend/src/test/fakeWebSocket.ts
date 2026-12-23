/** A controllable stand-in for the browser WebSocket (jsdom's would try to open a real socket). */
export class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readyState = FakeWebSocket.CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }

  static reset(): void {
    FakeWebSocket.instances = [];
  }

  /** Sockets the application has not closed. A correct client never has more than one. */
  static get open(): FakeWebSocket[] {
    return FakeWebSocket.instances.filter((s) => s.readyState !== FakeWebSocket.CLOSED);
  }

  static get last(): FakeWebSocket {
    const socket = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    if (!socket) throw new Error('no WebSocket was created');
    return socket;
  }

  get since(): number {
    return Number(new URL(this.url).searchParams.get('since'));
  }

  close(): void {
    this.readyState = FakeWebSocket.CLOSED;
  }

  /** The handshake finished. */
  accept(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }

  emit(frame: object): void {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }

  /** The network or the server dropped the connection. */
  drop(): void {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.();
  }
}

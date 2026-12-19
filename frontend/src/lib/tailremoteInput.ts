// Binary input encoder ported from LewisOrton/tailremote web/input-sender.js
// Wire layout matches backend/modules/tailremote/input_win32.py (opcodes 0x01..0x06, little-endian).

export const BIN_MOUSE_MOVE = 0x01;
export const BIN_MOUSE_DOWN = 0x02;
export const BIN_MOUSE_UP = 0x03;
export const BIN_WHEEL = 0x04;
export const BIN_KEY_DOWN = 0x05;
export const BIN_KEY_UP = 0x06;

const textEncoder = new TextEncoder();

export function toU16(norm: number): number {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(norm) ? norm : 0));
  return Math.round(clamped * 65535);
}

export function modifierMaskFromEvent(e: {
  shiftKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  metaKey?: boolean;
}): number {
  let mask = 0;
  if (e.shiftKey) mask |= 1;
  if (e.ctrlKey) mask |= 2;
  if (e.altKey) mask |= 4;
  if (e.metaKey) mask |= 8;
  return mask;
}

export function encodeMouseMove(mods: number, xNorm: number, yNorm: number, seq: number): Uint8Array {
  const buf = new ArrayBuffer(10);
  const view = new DataView(buf);
  view.setUint8(0, BIN_MOUSE_MOVE);
  view.setUint8(1, mods & 0xff);
  view.setUint16(2, toU16(xNorm), true);
  view.setUint16(4, toU16(yNorm), true);
  view.setUint32(6, seq >>> 0, true);
  return new Uint8Array(buf);
}

export function encodeMouseButton(
  isDown: boolean,
  mods: number,
  button: number,
  xNorm: number,
  yNorm: number,
  seq: number
): Uint8Array {
  const buf = new ArrayBuffer(11);
  const view = new DataView(buf);
  view.setUint8(0, isDown ? BIN_MOUSE_DOWN : BIN_MOUSE_UP);
  view.setUint8(1, mods & 0xff);
  view.setUint8(2, button & 0xff);
  view.setUint16(3, toU16(xNorm), true);
  view.setUint16(5, toU16(yNorm), true);
  view.setUint32(7, seq >>> 0, true);
  return new Uint8Array(buf);
}

export function encodeWheel(
  mods: number,
  pixelMode: boolean,
  hasCoords: boolean,
  xNorm: number,
  yNorm: number,
  dx: number,
  dy: number
): Uint8Array {
  const buf = new ArrayBuffer(15);
  const view = new DataView(buf);
  const flags = (pixelMode ? 1 : 0) | (hasCoords ? 2 : 0);
  view.setUint8(0, BIN_WHEEL);
  view.setUint8(1, mods & 0xff);
  view.setUint8(2, flags);
  view.setUint16(3, hasCoords ? toU16(xNorm) : 0, true);
  view.setUint16(5, hasCoords ? toU16(yNorm) : 0, true);
  view.setFloat32(7, Number.isFinite(dx) ? dx : 0, true);
  view.setFloat32(11, Number.isFinite(dy) ? dy : 0, true);
  return new Uint8Array(buf);
}

export function encodeKey(isDown: boolean, mods: number, repeat: boolean, code: string): Uint8Array | null {
  if (!code || code === 'Unidentified') return null;
  const encoded = textEncoder.encode(code);
  if (encoded.length === 0 || encoded.length > 255) return null;
  const out = new Uint8Array(4 + encoded.length);
  out[0] = isDown ? BIN_KEY_DOWN : BIN_KEY_UP;
  out[1] = mods & 0xff;
  out[2] = repeat ? 1 : 0;
  out[3] = encoded.length;
  out.set(encoded, 4);
  return out;
}

export interface RemoteInputBridge {
  sendMove: (xNorm: number, yNorm: number, mods: number, force?: boolean) => void;
  sendButton: (isDown: boolean, button: number, xNorm: number, yNorm: number, mods: number) => void;
  sendWheel: (xNorm: number, yNorm: number, dx: number, dy: number, mods: number) => void;
  sendKey: (isDown: boolean, code: string, mods: number, repeat: boolean) => void;
  sendTapKey: (code: string, mods?: number) => void;
  sendCombo: (codes: string[]) => void;
  sendUnicodeText: (text: string) => void;
  releaseAll: () => void;
}

export function createRemoteInputBridge(
  sendBinary: (bytes: Uint8Array) => void,
  sendJson: (payload: Record<string, unknown>) => void
): RemoteInputBridge {
  let pointerSeq = 0;
  let lastMoveAt = 0;
  let pendingMove: { x: number; y: number; mods: number } | null = null;
  let moveTimer: number | null = null;
  const heldKeys = new Set<string>();

  const nextSeq = () => {
    pointerSeq = (pointerSeq + 1) >>> 0;
    if (pointerSeq === 0) pointerSeq = 1;
    return pointerSeq;
  };

  const flushMove = () => {
    if (moveTimer !== null) {
      window.clearTimeout(moveTimer);
      moveTimer = null;
    }
    if (!pendingMove) return;
    const mv = pendingMove;
    pendingMove = null;
    lastMoveAt = performance.now();
    sendBinary(encodeMouseMove(mv.mods, mv.x, mv.y, nextSeq()));
  };

  return {
    sendMove(xNorm, yNorm, mods, force = false) {
      const now = performance.now();
      if (force || now - lastMoveAt >= 8) {
        pendingMove = null;
        if (moveTimer !== null) {
          window.clearTimeout(moveTimer);
          moveTimer = null;
        }
        lastMoveAt = now;
        sendBinary(encodeMouseMove(mods, xNorm, yNorm, nextSeq()));
        return;
      }
      pendingMove = { x: xNorm, y: yNorm, mods };
      if (moveTimer === null) {
        moveTimer = window.setTimeout(flushMove, Math.max(1, 8 - (now - lastMoveAt)));
      }
    },

    sendButton(isDown, button, xNorm, yNorm, mods) {
      pendingMove = null;
      if (moveTimer !== null) {
        window.clearTimeout(moveTimer);
        moveTimer = null;
      }
      sendBinary(encodeMouseButton(isDown, mods, button, xNorm, yNorm, nextSeq()));
    },

    sendWheel(xNorm, yNorm, dx, dy, mods) {
      sendBinary(encodeWheel(mods, true, true, xNorm, yNorm, dx, dy));
    },

    sendKey(isDown, code, mods, repeat) {
      const pkt = encodeKey(isDown, mods, repeat, code);
      if (!pkt) return;
      if (isDown) heldKeys.add(code);
      else heldKeys.delete(code);
      sendBinary(pkt);
    },

    sendTapKey(code, mods = 0) {
      const down = encodeKey(true, mods, false, code);
      const up = encodeKey(false, mods, false, code);
      if (down) sendBinary(down);
      if (up) sendBinary(up);
    },

    sendCombo(codes) {
      for (const code of codes) {
        const down = encodeKey(true, 0, false, code);
        if (down) sendBinary(down);
      }
      for (let i = codes.length - 1; i >= 0; i--) {
        const up = encodeKey(false, 0, false, codes[i]);
        if (up) sendBinary(up);
      }
    },

    sendUnicodeText(text) {
      if (!text) return;
      sendJson({ type: 'text', text });
    },

    releaseAll() {
      pendingMove = null;
      if (moveTimer !== null) {
        window.clearTimeout(moveTimer);
        moveTimer = null;
      }
      for (const code of heldKeys) {
        const up = encodeKey(false, 0, false, code);
        if (up) sendBinary(up);
      }
      heldKeys.clear();
      sendJson({ type: 'release-all' });
    },
  };
}

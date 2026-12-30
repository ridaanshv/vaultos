// VaultDesk v1 binary input encoder (original VaultOS wire protocol).
// Matches backend/modules/vaultdesk/input_win32.py (version 0x01, opcodes 0x10..0x15, little-endian).

export const VD_PROTO_VERSION = 0x01;
export const VD_OP_POINTER_MOVE = 0x10;
export const VD_OP_POINTER_DOWN = 0x11;
export const VD_OP_POINTER_UP = 0x12;
export const VD_OP_SCROLL = 0x13;
export const VD_OP_KEY_DOWN = 0x14;
export const VD_OP_KEY_UP = 0x15;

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

export function encodePointerMove(mods: number, xNorm: number, yNorm: number, seq: number): Uint8Array {
  const buf = new ArrayBuffer(11);
  const view = new DataView(buf);
  view.setUint8(0, VD_PROTO_VERSION);
  view.setUint8(1, VD_OP_POINTER_MOVE);
  view.setUint8(2, mods & 0xff);
  view.setUint16(3, toU16(xNorm), true);
  view.setUint16(5, toU16(yNorm), true);
  view.setUint32(7, seq >>> 0, true);
  return new Uint8Array(buf);
}

export function encodePointerButton(
  isDown: boolean,
  mods: number,
  button: number,
  xNorm: number,
  yNorm: number,
  seq: number
): Uint8Array {
  const buf = new ArrayBuffer(12);
  const view = new DataView(buf);
  view.setUint8(0, VD_PROTO_VERSION);
  view.setUint8(1, isDown ? VD_OP_POINTER_DOWN : VD_OP_POINTER_UP);
  view.setUint8(2, mods & 0xff);
  view.setUint8(3, button & 0xff);
  view.setUint16(4, toU16(xNorm), true);
  view.setUint16(6, toU16(yNorm), true);
  view.setUint32(8, seq >>> 0, true);
  return new Uint8Array(buf);
}

export function encodeScroll(
  mods: number,
  pixelMode: boolean,
  hasCoords: boolean,
  xNorm: number,
  yNorm: number,
  dx: number,
  dy: number
): Uint8Array {
  const buf = new ArrayBuffer(16);
  const view = new DataView(buf);
  const flags = (pixelMode ? 1 : 0) | (hasCoords ? 2 : 0);
  view.setUint8(0, VD_PROTO_VERSION);
  view.setUint8(1, VD_OP_SCROLL);
  view.setUint8(2, mods & 0xff);
  view.setUint8(3, flags);
  view.setUint16(4, hasCoords ? toU16(xNorm) : 0, true);
  view.setUint16(6, hasCoords ? toU16(yNorm) : 0, true);
  view.setFloat32(8, Number.isFinite(dx) ? dx : 0, true);
  view.setFloat32(12, Number.isFinite(dy) ? dy : 0, true);
  return new Uint8Array(buf);
}

export function encodeKey(isDown: boolean, mods: number, repeat: boolean, code: string): Uint8Array | null {
  if (!code || code === 'Unidentified') return null;
  const encoded = textEncoder.encode(code);
  if (encoded.length === 0 || encoded.length > 255) return null;
  const out = new Uint8Array(5 + encoded.length);
  out[0] = VD_PROTO_VERSION;
  out[1] = isDown ? VD_OP_KEY_DOWN : VD_OP_KEY_UP;
  out[2] = mods & 0xff;
  out[3] = repeat ? 1 : 0;
  out[4] = encoded.length;
  out.set(encoded, 5);
  return out;
}

export interface DeskInputBridge {
  sendMove: (xNorm: number, yNorm: number, mods: number, force?: boolean) => void;
  sendButton: (isDown: boolean, button: number, xNorm: number, yNorm: number, mods: number) => void;
  sendWheel: (xNorm: number, yNorm: number, dx: number, dy: number, mods: number) => void;
  sendKey: (isDown: boolean, code: string, mods: number, repeat: boolean) => void;
  sendTapKey: (code: string, mods?: number) => void;
  sendCombo: (codes: string[]) => void;
  sendUnicodeText: (text: string) => void;
  releaseAll: () => void;
}

export function createDeskInputBridge(
  sendBinary: (bytes: Uint8Array) => void,
  sendJson: (payload: Record<string, unknown>) => void
): DeskInputBridge {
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
    sendBinary(encodePointerMove(mv.mods, mv.x, mv.y, nextSeq()));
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
        sendBinary(encodePointerMove(mods, xNorm, yNorm, nextSeq()));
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
      sendBinary(encodePointerButton(isDown, mods, button, xNorm, yNorm, nextSeq()));
    },

    sendWheel(xNorm, yNorm, dx, dy, mods) {
      sendBinary(encodeScroll(mods, true, true, xNorm, yNorm, dx, dy));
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

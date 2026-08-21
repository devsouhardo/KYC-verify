// WebAuthn for the holder wallet (G6.6). Thin on purpose: the browser does the
// ceremony, the server does the checking, and this file only moves bytes
// between them in a shape JSON can carry.

function b64(buf: ArrayBuffer): string {
  return btoa(String.fromCharCode(...new Uint8Array(buf)))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replaceAll("=", "");
}

/** WebAuthn wants a BufferSource, and `Uint8Array` alone is now typed over
    `ArrayBufferLike` (which admits SharedArrayBuffer). Returning the buffer
    keeps it to the plain ArrayBuffer the API actually accepts. */
function bytes(s: string): ArrayBuffer {
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out.buffer;
}

/** Passkeys need a secure context and a platform authenticator. Checked before
    the button is offered, so nobody taps "Save with Face ID" on a device that
    was never going to show one. */
export async function passkeysAvailable(): Promise<boolean> {
  if (!window.PublicKeyCredential || !window.isSecureContext) return false;
  try {
    return await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable();
  } catch {
    return false;
  }
}

export interface Registration {
  client_data_json: string;
  public_key: string;
  credential_id: string;
}

/** Register a passkey against `challenge`. Returns null when the browser will
    not hand back a public key it can export — the caller falls back to the
    emailed link rather than storing something the server cannot check later. */
export async function register(opts: {
  challenge: string;
  rpId: string;
  userId: string;
  userName: string;
}): Promise<Registration | null> {
  const credential = (await navigator.credentials.create({
    publicKey: {
      // The challenge the server signed, verbatim: it verifies its own bytes
      // back out of clientDataJSON.
      challenge: bytes(opts.challenge),
      rp: { id: opts.rpId, name: "Veritas" },
      user: { id: bytes(opts.userId), name: opts.userName, displayName: opts.userName },
      pubKeyCredParams: [
        { type: "public-key", alg: -7 }, // ES256
        { type: "public-key", alg: -257 }, // RS256
      ],
      authenticatorSelection: {
        authenticatorAttachment: "platform",
        residentKey: "preferred",
        userVerification: "required",
      },
      timeout: 60_000,
    },
  })) as PublicKeyCredential | null;
  if (!credential) return null;

  const response = credential.response as AuthenticatorAttestationResponse;
  // getPublicKey() hands back DER SPKI, which is what lets the server verify
  // assertions with an ordinary crypto library and no CBOR parser. A null here
  // means an algorithm the browser will not export.
  const key = response.getPublicKey?.();
  if (!key) return null;

  return {
    client_data_json: new TextDecoder().decode(response.clientDataJSON),
    public_key: b64(key),
    credential_id: credential.id,
  };
}

export interface Assertion {
  client_data_json: string;
  authenticator_data: string;
  signature: string;
}

/** Prove possession of the passkey bound to this credential. */
export async function assert(opts: { challenge: string; rpId: string }): Promise<Assertion | null> {
  const credential = (await navigator.credentials.get({
    publicKey: {
      challenge: bytes(opts.challenge),
      rpId: opts.rpId,
      userVerification: "required",
      timeout: 60_000,
    },
  })) as PublicKeyCredential | null;
  if (!credential) return null;

  const response = credential.response as AuthenticatorAssertionResponse;
  return {
    client_data_json: new TextDecoder().decode(response.clientDataJSON),
    authenticator_data: b64(response.authenticatorData),
    signature: b64(response.signature),
  };
}

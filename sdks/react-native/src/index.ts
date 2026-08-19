/**
 * Event names and payloads are copy-exact with the Web SDK — see
 * sdks/README-contract.md. Bridges the native iOS/Android capture modules
 * (G8.4/G8.5, G8.2/G8.3); this package has no capture UI of its own.
 */
export type VeritasEvent =
  | { type: "ready"; status: string }
  | { type: "step"; name: string }
  | { type: "completed"; status: string }
  | { type: "error"; code: string };

export const VERSION = "0.1.0";

export class VeritasSDK {
  constructor(public readonly token: string) {}
}

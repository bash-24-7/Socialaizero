// Shared constants. REMOTION_FPS is inlined at bundle time (any REMOTION_* env var is).
export const FPS = Number(process.env.REMOTION_FPS) || 30;
export const WIDTH = 1080;
export const HEIGHT = 1920;

// Laser Arcade Nights palette (every video): bg #101020, neon mint
// #12E2A3, cyan #2CE8F5, magenta #FF006E, amber #FFBE0B. Panel/muted
// neutrals are derived tints of the background for legibility.
export const C = {
  bg: '#101020',
  panel: '#171733',
  panelLine: '#2CE8F5',
  text: '#F5F8FB',
  muted: '#8FA0B5',
  accent: '#12E2A3',
  slate: '#51627A',
  xBlue: '#2CE8F5',
  magenta: '#FF006E',
  gold: '#FFBE0B',
} as const;

export const FONT =
  "'Montserrat', 'Inter', 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif";

export const BRAND_Y = 140; // persistent logo + @handle (center line)
export const CAPTION_Y = 1320; // karaoke captions (center line)

export const sec = (s: number): number => Math.max(1, Math.round(s * FPS));

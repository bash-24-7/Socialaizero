// Shared constants. REMOTION_FPS is inlined at bundle time (any REMOTION_* env var is).
export const FPS = Number(process.env.REMOTION_FPS) || 30;
export const WIDTH = 1080;
export const HEIGHT = 1920;

export const C = {
  bg: '#06080D',
  panel: '#0F1520',
  panelLine: '#1E2938',
  text: '#F5F8FB',
  muted: '#8FA0B5',
  accent: '#00F5D4',
  slate: '#51627A',
  xBlue: '#1D9BF0',
} as const;

export const FONT =
  "'Montserrat', 'Inter', 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif";

export const BRAND_Y = 140; // persistent logo + @handle (center line)
export const CAPTION_Y = 1320; // karaoke captions (center line)

export const sec = (s: number): number => Math.max(1, Math.round(s * FPS));

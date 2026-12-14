import { createTheme } from '@mui/material/styles';

// Birdiary "field journal" design system — a deep forest canopy palette with a
// warm amber accent borrowed from autumn plumage, paired editorial-style
// display serif headlines (Fraunces) against calm Inter body text. This is a
// deliberate departure from the old orange dashboard chrome: dark glass
// navigation, pill-shaped actions, and an accent colour that is never green
// *or* orange. Light-only on purpose: the app has many surfaces with fixed
// light backgrounds, so an OS-driven dark mode would leave light text on
// light panels. Colors are emitted as CSS variables so custom stylesheets
// (footer, map popup, highlight panels) can reuse them via var(--mui-palette-*).
const FONT_STACK =
  '"Inter Variable", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';
const DISPLAY_FONT_STACK =
  '"Fraunces Variable", "Fraunces", Georgia, "Times New Roman", serif';

// Exposed as CSS vars (--birdiary-accent, --birdiary-canopy) for non-MUI
// stylesheets that want the same signature colours outside the palette.
export const ACCENT = '#C8732E';
export const ACCENT_DARK = '#9C5420';
export const CANOPY = '#0F2A20';

const theme = createTheme({
  cssVariables: true,
  palette: {
    mode: 'light',
    primary: { main: '#2E7D5B', dark: '#1F5A40', light: '#4CA57D', contrastText: '#ffffff' },
    // Secondary is the warm amber signature accent — used sparingly for
    // highlights, badges and the handful of CTAs that should stand apart
    // from the green chrome (never used for large surfaces).
    secondary: { main: ACCENT, dark: ACCENT_DARK, light: '#E0A066', contrastText: '#ffffff' },
    success: { main: '#2E7D5B' },
    background: { default: '#F7F4EC', paper: '#FFFFFF' },
    text: { primary: '#182420', secondary: '#55645C' },
    divider: 'rgba(30,42,36,0.12)',
  },
  shape: { borderRadius: 14 },
  typography: {
    fontFamily: FONT_STACK,
    h1: { fontFamily: DISPLAY_FONT_STACK, fontWeight: 600, letterSpacing: '-0.01em' },
    h2: { fontFamily: DISPLAY_FONT_STACK, fontWeight: 600, letterSpacing: '-0.01em' },
    h3: { fontFamily: DISPLAY_FONT_STACK, fontWeight: 600 },
    h4: { fontFamily: DISPLAY_FONT_STACK, fontWeight: 600 },
    h5: { fontFamily: DISPLAY_FONT_STACK, fontWeight: 600 },
    h6: { fontWeight: 700 },
    subtitle1: { fontWeight: 600 },
    button: { textTransform: 'none', fontWeight: 700, letterSpacing: 0 },
  },
  components: {
    MuiCssBaseline: {
      styleOverrides: {
        body: { WebkitFontSmoothing: 'antialiased' },
        '#mainView': { scrollBehavior: 'smooth' },
        ':root': {
          '--birdiary-accent': ACCENT,
          '--birdiary-accent-dark': ACCENT_DARK,
          '--birdiary-canopy': CANOPY,
        },
      },
    },
    MuiAppBar: {
      defaultProps: { color: 'primary', elevation: 0 },
      styleOverrides: {
        root: {
          backgroundColor: CANOPY,
          backgroundImage: 'none',
          borderBottom: '1px solid rgba(255,255,255,0.08)',
          boxShadow: '0 1px 2px rgba(0,0,0,0.2), 0 12px 32px -20px rgba(0,0,0,0.65)',
        },
      },
    },
    MuiButton: {
      defaultProps: { disableElevation: true },
      styleOverrides: {
        root: { borderRadius: 999, paddingInline: 20 },
        sizeSmall: { borderRadius: 999, paddingInline: 14 },
        outlined: { borderWidth: 1.5 },
      },
    },
    MuiPaper: {
      styleOverrides: {
        root: { backgroundImage: 'none' },
        rounded: { borderRadius: 16 },
      },
    },
    MuiCard: {
      defaultProps: { elevation: 0 },
      styleOverrides: {
        root: {
          borderRadius: 4,
          borderTop: `3px solid ${ACCENT}`,
          border: '1px solid var(--mui-palette-divider)',
          borderTopWidth: 3,
          borderTopColor: ACCENT,
          boxShadow: '0 1px 3px rgba(16,24,20,0.05), 0 10px 30px -18px rgba(16,24,20,0.35)',
        },
      },
    },
    MuiOutlinedInput: { styleOverrides: { root: { borderRadius: 10 } } },
    MuiChip: { styleOverrides: { root: { borderRadius: 999, fontWeight: 700 } } },
    MuiTab: { styleOverrides: { root: { textTransform: 'none', fontWeight: 700 } } },
    MuiTooltip: { styleOverrides: { tooltip: { borderRadius: 8, fontSize: '0.78rem' } } },
    MuiLink: { defaultProps: { underline: 'hover' } },
  },
});

export default theme;

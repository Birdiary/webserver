import { createTheme } from '@mui/material/styles';

// Birdiary design system: layout, typography and components from the redesign,
// colours kept from the original dashboard — orange chrome (app bar, footer)
// with dark-orange accents on white. Light-only on purpose: the app has many
// surfaces with fixed light backgrounds, so an OS-driven dark mode would leave
// light text on light panels. Colors are emitted as CSS variables so custom
// stylesheets (footer, map popup, highlight panels) can reuse them via
// var(--mui-palette-*).
const FONT_STACK =
  '"Inter Variable", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';
const DISPLAY_FONT_STACK =
  '"Fraunces Variable", "Fraunces", Georgia, "Times New Roman", serif';

// Exposed as CSS vars (--birdiary-accent, --birdiary-canopy) for non-MUI
// stylesheets that want the same signature colours outside the palette.
export const ACCENT = '#FFA500';
export const ACCENT_DARK = '#FF8C00';
export const CANOPY = '#FFA500';

const theme = createTheme({
  cssVariables: true,
  palette: {
    mode: 'light',
    primary: { main: '#FF8C00', dark: '#E07000', light: '#FFB347', contrastText: '#ffffff' },
    secondary: { main: ACCENT, dark: ACCENT_DARK, light: '#FFC04D', contrastText: '#ffffff' },
    success: { main: '#4CAF50' },
    background: { default: '#FFFFFF', paper: '#FFFFFF' },
    text: { primary: '#212121', secondary: '#616161' },
    divider: 'rgba(0,0,0,0.12)',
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

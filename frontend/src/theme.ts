import { createTheme } from '@mui/material/styles';

export const spatialTokens = {
  canvas: '#0B0F17', chrome: 'rgba(13, 19, 33, 0.80)',
  glass: 'linear-gradient(145deg, rgba(24, 39, 57, .84), rgba(15, 23, 42, .72))',
  data: '#0F172A', blur: 'blur(16px) saturate(145%)',
  border: 'rgba(148, 163, 184, .22)', accent: '#67E8F9', muted: '#A6B5C7',
  gradient: 'linear-gradient(120deg, #08758B, #5741B8)',
  provenance: {
    verified: { color: '#6EE7B7', background: '#0B392F', border: '#27695B' },
    overridden: { color: '#FCD34D', background: '#3A2C10', border: '#826626' },
    inferred: { color: '#7DD3FC', background: '#142D48', border: '#315E80' },
    pending: { color: '#FDA4AF', background: '#402034', border: '#863E58' },
  },
};

export const spatialGlassTheme = createTheme({
  palette: {
    mode: 'dark', primary: { main: '#67e8f9', contrastText: '#07131c' },
    background: { default: spatialTokens.canvas, paper: spatialTokens.data },
    text: { primary: '#f1f5f9', secondary: '#a6b5c7' },
    divider: '#304155',
  },
  typography: { fontFamily: 'Inter, system-ui, sans-serif', body1: { fontSize: '1rem' },
    body2: { fontSize: '.9375rem' }, button: { textTransform: 'none', fontWeight: 650 } },
  shape: { borderRadius: 10 },
  components: {
    MuiCssBaseline: { styleOverrides: { ':root': {
      '--canvas': spatialTokens.canvas, '--chrome': spatialTokens.chrome, '--glass': spatialTokens.glass,
      '--data-surface': spatialTokens.data, '--border': spatialTokens.border,
      '--muted': spatialTokens.muted, '--accent': spatialTokens.accent,
      '--glass-blur': spatialTokens.blur, '--primary-gradient': spatialTokens.gradient,
    } } },
    MuiButton: { defaultProps: { disableElevation: true }, styleOverrides: {
      containedPrimary: { background: spatialTokens.gradient, color: '#fff', border: '1px solid #7a9af4' },
    } },
    MuiPaper: { styleOverrides: { root: { backgroundImage: 'none' } } },
    MuiChip: { styleOverrides: { root: {
      '&[data-provenance]': { fontSize: '.7rem', fontWeight: 650, border: '1px solid' },
      ...Object.fromEntries(Object.entries(spatialTokens.provenance).map(([key, value]) =>
        [`&[data-provenance="${key}"]`, { color: value.color, background: value.background,
          borderColor: value.border }])),
    } } },
    MuiAlert: { defaultProps: { variant: 'outlined' } },
  },
});

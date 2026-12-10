import { createTheme } from '@mui/material/styles';

export const spatialGlass = createTheme({
  palette: {
    mode: 'dark', primary: { main: '#67e8f9', contrastText: '#07131c' },
    background: { default: '#0b0f17', paper: '#111a28' },
    text: { primary: '#f1f5f9', secondary: '#a6b5c7' },
    divider: '#304155',
  },
  typography: { fontFamily: 'Inter, system-ui, sans-serif', button: { textTransform: 'none', fontWeight: 650 } },
  shape: { borderRadius: 10 },
  components: {
    MuiButton: { defaultProps: { disableElevation: true } },
    MuiAlert: { defaultProps: { variant: 'outlined' } },
  },
});

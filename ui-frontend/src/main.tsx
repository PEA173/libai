import ReactDOM from 'react-dom/client';
import App from './App';
import './styles/tailwind.css';
import './styles/globals.css';
import './styles/components.css';
import './styles/theme.css';
import './design-system/components.css';
import './design-system/motion/glyph.css';
/* T-388：浮层尺寸唯一真源（放在最后，覆盖各文件自己的尺寸声明） */
import './design-system/layout/panelBounds.css';
import './styles/mobile.css';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <App />
);

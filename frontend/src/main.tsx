import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import './board.css'
import './board-v4.css'
import './theme-v5.css'
import './theme-v6.css'
import './minute-review.css'
import './volume-structure.css'
import './watch-archive.css'
import './desktop.css'
import App from './board/BoardApp.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

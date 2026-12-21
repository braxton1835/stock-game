# stock-game

A daily stock guessing game. Everyone gets the same mystery company each day and has six guesses. Each guess is compared with the answer on sector, market cap, P/E, dividend yield and headquarters.

"Mystery Ticker" is a placeholder name. The real name comes later.

## Files

| File | What it holds |
| --- | --- |
| `index.html` | The page layout |
| `style.css` | Fonts, colours and spacing |
| `game.js` | Game rules, the daily answer, guessing, sharing |
| `data/companies.js` | The 50 companies and their numbers. The data pipeline will regenerate this file. |
| `data/logos.js` | Logo shapes from the Simple Icons project, for the logo clue |

## Playing it on your computer

Download the repo and open `index.html` in a browser. No install or server is needed.

## About the data

The market cap, P/E and yield numbers are rough mid-2025 figures and have not been checked against a market data source yet. Replacing them with real data is the next step.

The order of companies in `data/companies.js` sets the daily schedule. Adding, removing or reordering companies changes which company falls on which day.

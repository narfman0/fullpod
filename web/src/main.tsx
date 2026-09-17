import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { installConsoleTail } from "./report";
import "./app.css";
import "./lobby.css";
import "./deckbuilder.css";
import "./board.css";
import "./report.css";
import "./health.css";

installConsoleTail();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

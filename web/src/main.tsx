import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { installConsoleTail } from "./report";
import "./app.css";

installConsoleTail();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

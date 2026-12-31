import { createRoot } from "react-dom/client";
import Chat from "./Chat.jsx";
import Dashboard from "./Dashboard.jsx";
import "./styles.css";

createRoot(document.getElementById("root")).render(location.pathname.startsWith("/dashboard") ? <Dashboard /> : <Chat />);

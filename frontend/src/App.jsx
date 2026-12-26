import { Navigate, Route, Routes } from "react-router-dom";
import AppLayout from "./layouts/AppLayout.jsx";
import ProtectedRoute from "./routes/ProtectedRoute.jsx";
import { Dashboard, Diagnostics, Uploads, Incidents, PublicStatus } from "./pages/Reliability.jsx";
import Login from "./pages/Login.jsx";
export default function App(){
 return <Routes>
  <Route path="/login" element={<Login/>}/>
  <Route path="/status/:id" element={<PublicStatus/>}/>
  <Route path="/" element={<ProtectedRoute><AppLayout/></ProtectedRoute>}>
   <Route index element={<Navigate to="/dashboard" replace/>}/>
   <Route path="dashboard" element={<Dashboard/>}/>
   <Route path="diagnostics" element={<Diagnostics/>}/>
   <Route path="traffic" element={<Uploads key="pcap" kind="pcap"/>}/>
   <Route path="upload" element={<Uploads key="logs" kind="logs"/>}/>
   <Route path="incidents" element={<Incidents/>}/>
  </Route>
  <Route path="*" element={<Navigate to="/dashboard" replace/>}/>
 </Routes>
}

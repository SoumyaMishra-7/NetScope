import { Navigate, useLocation } from "react-router-dom";
import { token } from "../services/reliability";
export default function ProtectedRoute({children}){
 const location=useLocation();
 return token()?children:<Navigate to="/login" replace state={{from:location.pathname}}/>;
}

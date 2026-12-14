import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import type { Role } from "./api/types";
import { useAuth } from "./auth/AuthContext";
import { Layout } from "./components/Layout";
import { Loading } from "./components/States";
import { AskPage } from "./pages/AskPage";
import { DocumentDetailPage } from "./pages/DocumentDetailPage";
import { DocumentsPage } from "./pages/DocumentsPage";
import { EvaluationPage } from "./pages/EvaluationPage";
import { FeedbackPage } from "./pages/FeedbackPage";
import { JobsPage } from "./pages/JobsPage";
import { LoginPage } from "./pages/LoginPage";
import { SourcePage } from "./pages/SourcePage";
import { UsagePage } from "./pages/UsagePage";
import { WorkspacePage } from "./pages/WorkspacePage";

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <Loading label="Checking session…" />;
  if (!user) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

/** Hides pages the role cannot use; the API enforces the same rule. */
function RequireRole({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { can } = useAuth();
  return can(...roles) ? <>{children}</> : <Navigate to="/" replace />;
}

export default function App() {
  const { user } = useAuth();
  return (
    <Routes>
      <Route path="/login" element={user ? <Navigate to="/" replace /> : <LoginPage />} />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<AskPage />} />
        <Route path="documents" element={<DocumentsPage />} />
        <Route path="documents/:id" element={<DocumentDetailPage />} />
        <Route path="documents/:id/pages/:page" element={<SourcePage />} />
        <Route
          path="jobs"
          element={
            <RequireRole roles={["admin", "editor"]}>
              <JobsPage />
            </RequireRole>
          }
        />
        <Route
          path="feedback"
          element={
            <RequireRole roles={["admin"]}>
              <FeedbackPage />
            </RequireRole>
          }
        />
        <Route
          path="evaluation"
          element={
            <RequireRole roles={["admin"]}>
              <EvaluationPage />
            </RequireRole>
          }
        />
        <Route
          path="workspace"
          element={
            <RequireRole roles={["admin"]}>
              <WorkspacePage />
            </RequireRole>
          }
        />
        <Route
          path="usage"
          element={
            <RequireRole roles={["admin"]}>
              <UsagePage />
            </RequireRole>
          }
        />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

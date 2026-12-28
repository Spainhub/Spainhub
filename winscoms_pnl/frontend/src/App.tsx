import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import { RequireAuth, RequireOrg, RequirePlatformAdmin } from "./components/RequireAuth";
import AdminPage from "./features/admin/AdminPage";
import LogsPage from "./features/admin/LogsPage";
import ConnectionsPage from "./features/connections/ConnectionsPage";
import AnalyticsPage from "./features/analytics/AnalyticsPage";
import Dashboard from "./features/dashboard/Dashboard";
import CostsPage from "./features/costs/CostsPage";
import ExpensesPage from "./features/expenses/ExpensesPage";
import LoginPage from "./features/LoginPage";
import ReconciliationPage from "./features/reconciliation/ReconciliationPage";
import PnlPage from "./features/pnl/PnlPage";
import SettingsPage from "./features/settings/SettingsPage";
import { EmptyState } from "./components/ui";

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<RequireAuth><Layout /></RequireAuth>}>
        <Route index element={<RequireOrg><Dashboard /></RequireOrg>} />
        <Route path="analytics" element={<RequireOrg><AnalyticsPage /></RequireOrg>} />
        <Route path="pnl" element={<RequireOrg><PnlPage /></RequireOrg>} />
        <Route path="connections" element={<RequireOrg><ConnectionsPage /></RequireOrg>} />
        <Route path="costs" element={<RequireOrg><CostsPage /></RequireOrg>} />
        <Route path="expenses" element={<RequireOrg><ExpensesPage /></RequireOrg>} />
        <Route path="reconciliation" element={<RequireOrg><ReconciliationPage /></RequireOrg>} />
        <Route path="settings" element={<RequireOrg><SettingsPage /></RequireOrg>} />
        <Route path="admin" element={<RequirePlatformAdmin><AdminPage /></RequirePlatformAdmin>} />
        <Route path="logs" element={<RequirePlatformAdmin><LogsPage /></RequirePlatformAdmin>} />
        <Route path="*" element={<EmptyState title="Страница не найдена" />} />
      </Route>
    </Routes>
  );
}

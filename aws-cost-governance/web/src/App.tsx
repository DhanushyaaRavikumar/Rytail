import { Route, Routes } from "react-router"

import { Layout } from "@/components/layout"
import { AccountDetailPage } from "@/pages/account-detail"
import { AccountsPage } from "@/pages/accounts"
import { AlertsPage } from "@/pages/alerts"
import { GovernancePage } from "@/pages/governance"
import { HealthPage } from "@/pages/health"
import { NotFoundPage } from "@/pages/not-found"
import { OverviewPage } from "@/pages/overview"
import { ResourcesPage } from "@/pages/resources"
import { ServicesPage } from "@/pages/services"
import { SettingsPage } from "@/pages/settings"

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<OverviewPage />} />
        <Route path="accounts" element={<AccountsPage />} />
        <Route path="accounts/:accountId" element={<AccountDetailPage />} />
        <Route path="services" element={<ServicesPage />} />
        <Route path="resources" element={<ResourcesPage />} />
        <Route path="governance" element={<GovernancePage />} />
        <Route path="alerts" element={<AlertsPage />} />
        <Route path="health" element={<HealthPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}

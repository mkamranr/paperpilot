import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "@/features/auth/AuthProvider";
import {
  ForgotPasswordPage,
  LoginPage,
  RegisterPage,
  ResetPasswordPage,
  VerifyEmailPage,
} from "@/features/auth/AuthPages";
import { DashboardPage } from "@/features/dashboard/DashboardPage";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { AdminPage } from "@/features/admin/AdminPage";
import { DocumentsPage } from "@/features/documents/DocumentsPage";
import { DocumentPage } from "@/features/documents/DocumentPage";
import { SearchPage } from "@/features/search/SearchPage";
import { ChatHistoryPage, ConversationPage } from "@/features/chat/ChatPages";
import { ComparisonPage, ComparisonsPage } from "@/features/comparisons/ComparisonPages";
import { TranslationPage, TranslationsPage } from "@/features/translations/TranslationPages";
import { ExtractionPage, ExtractionsPage } from "@/features/extractions/ExtractionPages";
import { ReportsPage } from "@/features/reports/ReportsPage";
import { AppLayout } from "@/layouts/AppLayout";

function FullScreenSpinner() {
  return (
    <div className="flex min-h-dvh items-center justify-center" role="status" aria-label="Loading">
      <span className="size-6 animate-spin rounded-full border-2 border-brand-600 border-t-transparent" />
    </div>
  );
}

function RequireAuth({ children, admin }: { children: ReactNode; admin?: boolean }) {
  const { status, user } = useAuth();
  const location = useLocation();
  if (status === "loading") return <FullScreenSpinner />;
  if (status === "anonymous") return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  // UI guard only; the backend enforces admin access on every /admin endpoint.
  if (admin && user?.role !== "admin") return <Navigate to="/" replace />;
  return <>{children}</>;
}

function AnonymousOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  if (status === "loading") return <FullScreenSpinner />;
  if (status === "authenticated") return <Navigate to="/" replace />;
  return <>{children}</>;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<AnonymousOnly><LoginPage /></AnonymousOnly>} />
      <Route path="/register" element={<AnonymousOnly><RegisterPage /></AnonymousOnly>} />
      <Route path="/forgot-password" element={<AnonymousOnly><ForgotPasswordPage /></AnonymousOnly>} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/verify-email" element={<VerifyEmailPage />} />
      <Route element={<RequireAuth><AppLayout /></RequireAuth>}>
        <Route index element={<DashboardPage />} />
        <Route path="documents" element={<DocumentsPage />} />
        <Route path="documents/:id" element={<DocumentPage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="chat" element={<ChatHistoryPage />} />
        <Route path="chat/:id" element={<ConversationPage />} />
        <Route path="comparisons" element={<ComparisonsPage />} />
        <Route path="comparisons/:id" element={<ComparisonPage />} />
        <Route path="translations" element={<TranslationsPage />} />
        <Route path="translations/:id" element={<TranslationPage />} />
        <Route path="extractions" element={<ExtractionsPage />} />
        <Route path="extractions/:id" element={<ExtractionPage />} />
        <Route path="reports" element={<ReportsPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="admin" element={<RequireAuth admin><AdminPage /></RequireAuth>} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

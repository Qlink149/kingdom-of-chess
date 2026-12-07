import React, { Suspense, lazy } from "react";
import "@/App.css";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { ThemeProvider, useTheme } from "./context/ThemeContext";
import { Toaster } from "./components/ui/sonner";
const LoginPage = lazy(() => import("./pages/LoginPage"));
const DashboardPage = lazy(() => import("./pages/DashboardPage"));
const CampaignsPage = lazy(() => import("./pages/CampaignsPage"));
const AICallingPage = lazy(() => import("./pages/AICallingPage"));
const ClassRemindersPage = lazy(() => import("./pages/ClassRemindersPage"));
const MyDashboardPage = lazy(() => import("./pages/MyDashboardPage"));
const DashboardLayout = lazy(() => import("./components/layout/DashboardLayout"));

const LoadingScreen = () => (
  <div className="min-h-screen bg-[#F3EFE6] flex items-center justify-center">
    <p className="text-[#1B3A6B] animate-pulse">Loading...</p>
  </div>
);

const PageSuspense = ({ children }) => (
  <Suspense fallback={<LoadingScreen />}>{children}</Suspense>
);

const ProtectedRoute = ({ children }) => {
  const { isAuthenticated, loading } = useAuth();
  if (loading) return <LoadingScreen />;
  if (!isAuthenticated) return <Navigate to="/login" replace />;
  return children;
};

const AdminRoute = ({ children }) => {
  const { isAuthenticated, loading, isAdmin } = useAuth();
  if (loading) return <LoadingScreen />;
  if (!isAuthenticated) return <Navigate to="/login" replace />;
  if (!isAdmin) return <Navigate to="/my-dashboard" replace />;
  return children;
};

const SalesRoute = ({ children }) => {
  const { isAuthenticated, loading, isAdmin } = useAuth();
  if (loading) return <LoadingScreen />;
  if (!isAuthenticated) return <Navigate to="/login" replace />;
  if (isAdmin) return <Navigate to="/dashboard" replace />;
  return children;
};

const HomeRedirect = () => {
  const { isAdmin, loading } = useAuth();
  if (loading) return <LoadingScreen />;
  return <Navigate to={isAdmin ? "/dashboard" : "/my-dashboard"} replace />;
};

const PublicRoute = ({ children }) => {
  const { isAuthenticated, loading, isAdmin } = useAuth();
  if (loading) return <LoadingScreen />;
  if (isAuthenticated) {
    return <Navigate to={isAdmin ? "/dashboard" : "/my-dashboard"} replace />;
  }
  return children;
};

function AppRoutes() {
  return (
    <Routes>
      <Route
        path="/login"
        element={
          <PublicRoute>
            <PageSuspense>
              <LoginPage />
            </PageSuspense>
          </PublicRoute>
        }
      />
      <Route
        path="/"
        element={
          <ProtectedRoute>
            <PageSuspense>
              <DashboardLayout />
            </PageSuspense>
          </ProtectedRoute>
        }
      >
        <Route index element={<HomeRedirect />} />
        <Route
          path="dashboard"
          element={
            <AdminRoute>
              <PageSuspense>
                <DashboardPage />
              </PageSuspense>
            </AdminRoute>
          }
        />
        <Route
          path="my-dashboard"
          element={
            <SalesRoute>
              <PageSuspense>
                <MyDashboardPage />
              </PageSuspense>
            </SalesRoute>
          }
        />
        <Route path="virtual-customer" element={<Navigate to="/" replace />} />
        <Route path="customer/:id" element={<Navigate to="/" replace />} />
        <Route
          path="ai-calling"
          element={
            <PageSuspense>
              <AICallingPage />
            </PageSuspense>
          }
        />
        <Route
          path="reminders"
          element={
            <PageSuspense>
              <ClassRemindersPage />
            </PageSuspense>
          }
        />
        <Route
          path="campaigns"
          element={
            <AdminRoute>
              <PageSuspense>
                <CampaignsPage />
              </PageSuspense>
            </AdminRoute>
          }
        />
        <Route path="sales-dashboard" element={<Navigate to="/" replace />} />
        <Route path="marketing-dashboard" element={<Navigate to="/" replace />} />
        <Route path="notifications" element={<Navigate to="/" replace />} />
        <Route path="settings" element={<Navigate to="/" replace />} />
      </Route>
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  );
}

function ThemedToaster() {
  const { darkMode } = useTheme();
  return <Toaster position="top-right" theme={darkMode ? "dark" : "light"} />;
}

function App() {
  return (
    <BrowserRouter>
      <ThemeProvider>
        <AuthProvider>
          <AppRoutes />
          <ThemedToaster />
        </AuthProvider>
      </ThemeProvider>
    </BrowserRouter>
  );
}

export default App;

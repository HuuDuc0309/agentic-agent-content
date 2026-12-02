import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "@/components/Layout";
import { FootageLibraryPage } from "@/pages/FootageLibraryPage";
import { FootageVerifyPage } from "@/pages/FootageVerifyPage";
import { NewProjectPage } from "@/pages/NewProjectPage";
import { OutputManifestPage } from "@/pages/OutputManifestPage";
import { ProjectsPage } from "@/pages/ProjectsPage";
import { ScriptBrainstormPage } from "@/pages/ScriptBrainstormPage";
import { TopicsPage } from "@/pages/TopicsPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: 1,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/" element={<Navigate to="/projects" replace />} />
            <Route path="/topics" element={<TopicsPage />} />
            <Route path="/projects" element={<ProjectsPage />} />
            <Route path="/projects/new" element={<NewProjectPage />} />
            <Route path="/projects/:id/script" element={<ScriptBrainstormPage />} />
            <Route path="/projects/:id/footage" element={<FootageVerifyPage />} />
            <Route path="/projects/:id/output" element={<OutputManifestPage />} />
            <Route path="/footage" element={<FootageLibraryPage />} />
            <Route path="*" element={<Navigate to="/projects" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;

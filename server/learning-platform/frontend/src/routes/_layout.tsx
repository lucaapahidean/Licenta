import { createFileRoute, Outlet, redirect } from "@tanstack/react-router"

import { Footer } from "@/components/Common/Footer"
import { NotificationBell } from "@/components/Common/NotificationBell"
import AppSidebar from "@/components/Sidebar/AppSidebar"
import {
  SidebarInset,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { ExamLockProvider, useExamLock } from "@/hooks/useExamLock"
import { isLoggedIn } from "@/hooks/useAuth"

export const Route = createFileRoute("/_layout")({
  component: Layout,
  beforeLoad: async ({ location }) => {
    if (!isLoggedIn()) {
      // Remember where we were headed (e.g. the SEB start URL
      // /assignments/<id>) so login can return the student there instead of
      // dropping them on the dashboard.
      throw redirect({ to: "/login", search: { redirect: location.href } })
    }
  },
})

function LayoutHeader() {
  const { locked } = useExamLock()
  return (
    <header className="sticky top-0 z-10 flex h-16 shrink-0 items-center justify-between gap-2 border-b bg-background/95 backdrop-blur px-4">
      {locked ? (
        <span className="text-sm font-medium text-muted-foreground">
          Exam in progress
        </span>
      ) : (
        <SidebarTrigger className="-ml-1 text-muted-foreground" />
      )}
      {!locked && <NotificationBell />}
    </header>
  )
}

function Layout() {
  return (
    <ExamLockProvider>
      <SidebarProvider>
        <AppSidebar />
        <SidebarInset>
          <LayoutHeader />
          <main className="flex-1 p-6 md:p-8">
            <div className="mx-auto max-w-7xl">
              <Outlet />
            </div>
          </main>
          <Footer />
        </SidebarInset>
      </SidebarProvider>
    </ExamLockProvider>
  )
}

export default Layout

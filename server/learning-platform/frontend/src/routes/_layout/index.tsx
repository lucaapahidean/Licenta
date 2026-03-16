import { createFileRoute } from "@tanstack/react-router"
import { Bell, BookOpen, ClipboardList } from "lucide-react"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import useAuth from "@/hooks/useAuth"

export const Route = createFileRoute("/_layout/")({
  component: Dashboard,
})

function StatCard({
  title,
  value,
  icon: Icon,
}: {
  title: string
  value: string | number
  icon: React.FC<React.SVGProps<SVGSVGElement>>
}) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between pb-2">
        <CardTitle className="text-sm font-medium text-muted-foreground">
          {title}
        </CardTitle>
        <Icon className="h-4 w-4 text-muted-foreground" />
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-bold">{value}</div>
      </CardContent>
    </Card>
  )
}

function Dashboard() {
  const { user: currentUser } = useAuth()

  return (
    <div className="flex flex-col gap-8">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">
          Welcome back, {currentUser?.full_name || currentUser?.email}
        </h1>
        <p className="text-muted-foreground">
          {currentUser?.role === "professor"
            ? "Manage your courses and review student submissions."
            : currentUser?.role === "admin"
              ? "Monitor the system and manage users."
              : "View your courses and work on assignments."}
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        <StatCard title="Courses" value="-" icon={BookOpen} />
        <StatCard title="Assignments" value="-" icon={ClipboardList} />
        <StatCard title="Notifications" value="-" icon={Bell} />
      </div>

      <p className="text-sm text-muted-foreground">
        Use the sidebar to navigate between courses, assignments, and
        workspaces.
      </p>
    </div>
  )
}

import {
  BookOpen,
  CalendarDays,
  ClipboardList,
  Container,
  GraduationCap,
  Home,
  Lock,
  Users,
  UsersRound,
} from "lucide-react"

import { SidebarAppearance } from "@/components/Common/Appearance"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
} from "@/components/ui/sidebar"
import useAuth from "@/hooks/useAuth"
import { useExamLock } from "@/hooks/useExamLock"
import { type Item, Main } from "./Main"
import { User } from "./User"

const studentItems: Item[] = [
  { icon: Home, title: "Dashboard", path: "/" },
  { icon: BookOpen, title: "Courses", path: "/courses" },
  { icon: ClipboardList, title: "Assignments", path: "/assignments" },
  { icon: GraduationCap, title: "Grades", path: "/grades" },
  { icon: CalendarDays, title: "Calendar", path: "/calendar" },
]

const professorItems: Item[] = [
  { icon: Home, title: "Dashboard", path: "/" },
  { icon: BookOpen, title: "Courses", path: "/courses" },
  { icon: ClipboardList, title: "Assignments", path: "/assignments" },
  { icon: GraduationCap, title: "Grades", path: "/grades" },
  { icon: CalendarDays, title: "Calendar", path: "/calendar" },
  { icon: Container, title: "Workspaces", path: "/workspaces" },
]

const adminItems: Item[] = [
  { icon: Home, title: "Dashboard", path: "/" },
  { icon: BookOpen, title: "Courses", path: "/courses" },
  { icon: ClipboardList, title: "Assignments", path: "/assignments" },
  { icon: GraduationCap, title: "Grades", path: "/grades" },
  { icon: CalendarDays, title: "Calendar", path: "/calendar" },
  { icon: Container, title: "Workspaces", path: "/workspaces" },
  { icon: UsersRound, title: "Groups", path: "/groups" },
  { icon: Users, title: "Admin", path: "/admin" },
]

export function AppSidebar() {
  const { user: currentUser } = useAuth()
  const { locked } = useExamLock()

  let items = studentItems
  if (currentUser?.role === "admin") {
    items = adminItems
  } else if (currentUser?.role === "professor") {
    items = professorItems
  }

  // During a locked-down SEB exam, strip every navigation link and the account
  // menu so the student cannot leave the assignment they are sitting.
  if (locked) {
    return (
      <Sidebar collapsible="icon">
        <SidebarContent>
          <div className="flex items-center gap-2 px-4 py-4 text-sm text-muted-foreground group-data-[collapsible=icon]:justify-center">
            <Lock className="h-4 w-4 shrink-0" />
            <span className="group-data-[collapsible=icon]:hidden">
              Navigation locked during exam
            </span>
          </div>
        </SidebarContent>
        <SidebarFooter>
          <SidebarAppearance />
        </SidebarFooter>
      </Sidebar>
    )
  }

  return (
    <Sidebar collapsible="icon">
      <SidebarContent className="pt-2">
        <Main items={items} />
      </SidebarContent>
      <SidebarFooter>
        <SidebarAppearance />
        <User user={currentUser} />
      </SidebarFooter>
    </Sidebar>
  )
}

export default AppSidebar

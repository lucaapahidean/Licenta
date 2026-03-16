import {
  BookOpen,
  ClipboardList,
  Container,
  Home,
  LayoutDashboard,
  Users,
} from "lucide-react"

import { SidebarAppearance } from "@/components/Common/Appearance"
import { Logo } from "@/components/Common/Logo"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
} from "@/components/ui/sidebar"
import useAuth from "@/hooks/useAuth"
import { type Item, Main } from "./Main"
import { User } from "./User"

const studentItems: Item[] = [
  { icon: Home, title: "Dashboard", path: "/" },
  { icon: BookOpen, title: "Courses", path: "/courses" },
  { icon: ClipboardList, title: "Assignments", path: "/assignments" },
]

const professorItems: Item[] = [
  { icon: Home, title: "Dashboard", path: "/" },
  { icon: BookOpen, title: "Courses", path: "/courses" },
  { icon: ClipboardList, title: "Assignments", path: "/assignments" },
  { icon: Container, title: "Workspaces", path: "/workspaces" },
]

const adminItems: Item[] = [
  { icon: Home, title: "Dashboard", path: "/" },
  { icon: BookOpen, title: "Courses", path: "/courses" },
  { icon: ClipboardList, title: "Assignments", path: "/assignments" },
  { icon: Container, title: "Workspaces", path: "/workspaces" },
  { icon: Users, title: "Admin", path: "/admin" },
  { icon: LayoutDashboard, title: "System", path: "/system" },
]

export function AppSidebar() {
  const { user: currentUser } = useAuth()

  let items = studentItems
  if (currentUser?.role === "admin") {
    items = adminItems
  } else if (currentUser?.role === "professor") {
    items = professorItems
  }

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader className="px-4 py-6 group-data-[collapsible=icon]:px-0 group-data-[collapsible=icon]:items-center">
        <Logo variant="responsive" />
      </SidebarHeader>
      <SidebarContent>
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

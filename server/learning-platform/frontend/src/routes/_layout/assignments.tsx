import { createFileRoute, Outlet } from "@tanstack/react-router"

export const Route = createFileRoute("/_layout/assignments")({
  component: () => <Outlet />,
})

import type * as React from "react"
import { NavLink, useLocation } from "react-router"

import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar"
import { useMeta } from "@/lib/api"
import { NAV, NAV_SECONDARY } from "@/lib/nav"

/** Collapsible sidebar (adapted from the shadcn dashboard-01 AppSidebar). Filters stay in the URL. */
export function AppSidebar(props: React.ComponentProps<typeof Sidebar>) {
  const { pathname, search } = useLocation()
  const { setOpenMobile } = useSidebar()
  const meta = useMeta()
  const isActive = (url: string) => (url === "/" ? pathname === "/" : pathname.startsWith(url))
  const item = (n: (typeof NAV)[number]) => (
    <SidebarMenuItem key={n.url}>
      <SidebarMenuButton asChild isActive={isActive(n.url)} tooltip={n.title}>
        <NavLink to={{ pathname: n.url, search }} onClick={() => setOpenMobile(false)}>
          <n.icon aria-hidden />
          <span>{n.title}</span>
        </NavLink>
      </SidebarMenuButton>
    </SidebarMenuItem>
  )
  return (
    <Sidebar collapsible="icon" {...props}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" asChild tooltip="AWS Cost Governance">
              <NavLink to={{ pathname: "/", search }}>
                <span
                  aria-hidden
                  className="bg-primary text-primary-foreground flex size-8 shrink-0 items-center justify-center rounded-md text-xs font-semibold"
                >
                  CG
                </span>
                <span className="grid leading-tight">
                  <span className="text-sm font-semibold">Cost Governance</span>
                  <span className="text-muted-foreground text-xs">AWS · read-only</span>
                </span>
              </NavLink>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupLabel>Cost</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>{NAV.map(item)}</SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
        <SidebarGroup className="mt-auto">
          <SidebarGroupLabel>System</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>{NAV_SECONDARY.map(item)}</SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter className="text-muted-foreground px-3 pb-3 text-xs group-data-[collapsible=icon]:hidden">
        {meta.data ? (
          <p>
            Metric <span className="text-foreground font-medium">{meta.data.metric}</span> · {meta.data.currency}
          </p>
        ) : null}
      </SidebarFooter>
    </Sidebar>
  )
}

import type { LucideIcon } from 'lucide-react';

export interface NavItem {
    id: string;
    label: string; // Ukrainian, from reference/strings.md
    icon: LucideIcon;
    permission?: string; // hidden without it (server still enforces)
}

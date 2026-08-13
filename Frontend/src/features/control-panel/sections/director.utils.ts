// Role dictionaries (ROLE_PRIORITY, SPECIALIZATIONS, normalizeRoleKey,
// getRoleLabel) live in @/lib/roles — this file keeps only the director
// screens' presentation helpers.

export const REASON_LABELS: Record<string, string> = {
    sick: '🏥 Лікарняний',
    vacation: '🌴 Відпустка',
    personal: 'Відгул',
    truancy: '🚫 Прогул',
};

export const formatTime = (h: number, m: number) => {
    if (h > 0 && m > 0) return `${h}г ${m}хв`;
    if (h > 0) return `${h}г`;
    if (m > 0) return `${m}хв`;
    return '0г';
};

// 🔥 AGGRESSIVE NAME SHORTENING ("Бражник Станіслав" -> "Бражник С.")
export const shortenName = (fullName: string) => {
    const [first, second, third] = fullName.trim().split(/\s+/);
    if (!first) return '';
    if (!second) return first;
    if (!third) return `${first} ${second.charAt(0)}.`;
    return `${first} ${second.charAt(0)}. ${third.charAt(0)}.`;
};

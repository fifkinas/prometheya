export const ROLE_PRIORITY: Record<string, number> = {
    director: 1,
    super_admin: 2,
    hr: 3,
    shift_supervisor: 4,
    sub_admin: 5,
    senior_solderer: 8,
    senior_welder: 9,
    solderer: 10,
    welder: 11,
    assembler: 12,
    preparator: 13,
    feeder: 14,
    packer: 15,
    handyman: 16,
    trainee: 17,
    student: 18,
};

export const SPECIALIZATIONS = [
    { value: '', label: 'Без посади' },
    { value: 'director', label: 'Директор' },
    { value: 'super_admin', label: 'Керівник' },
    { value: 'shift_supervisor', label: 'Керівник зміни' }, // ADDED
    { value: 'sub_admin', label: 'Бригадир' }, // ADDED
    { value: 'group_leader', label: 'Груп лідер' }, // ADDED
    { value: 'hr', label: 'HR-Менеджер' },
    { value: 'product_engineer', label: 'Продукт інженер' },
    { value: 'industrial_engineer', label: 'Індастріал інженер' },
    { value: 'senior_solderer', label: 'Старший пайщик' },
    { value: 'senior_welder', label: 'Старший сварщик' },
    { value: 'solderer', label: 'Пайщик' },
    { value: 'welder', label: 'Сварщик' },
    { value: 'assembler', label: 'Оператор позиції комплектування' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'packer', label: 'Упаковщик' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'trainee', label: 'Стажер' },
    { value: 'student', label: 'Студент' },
];

export const REASON_LABELS: Record<string, string> = {
    sick: '🏥 Лікарняний',
    vacation: '🌴 Відпустка',
    personal: 'Відгул',
    truancy: '🚫 Прогул',
};

export const normalizeRoleKey = (dbVal: string | null | undefined) => {
    if (!dbVal) return '';
    const safeVal = dbVal.trim().toLowerCase();
    const foundByValue = SPECIALIZATIONS.find((s) => s.value.toLowerCase() === safeVal);
    if (foundByValue) return foundByValue.value;
    const foundByLabel = SPECIALIZATIONS.find((s) => s.label.toLowerCase() === safeVal);
    return foundByLabel ? foundByLabel.value : dbVal;
};

export const getRoleLabel = (val: string | null | undefined) => {
    if (!val) return 'Без посади';
    const spec = SPECIALIZATIONS.find((s) => s.value === normalizeRoleKey(val));
    return spec ? spec.label : val;
};

export const formatTime = (h: number, m: number) => {
    if (h > 0 && m > 0) return `${h}г ${m}хв`;
    if (h > 0) return `${h}г`;
    if (m > 0) return `${m}хв`;
    return '0г';
};

// 🔥 AGGRESSIVE NAME SHORTENING ("Бражник Станіслав" -> "Бражник С.")
export const shortenName = (fullName: string) => {
    if (!fullName) return '';
    const parts = fullName.trim().split(/\s+/);
    if (parts.length === 1) return parts[0];
    if (parts.length === 2) return `${parts[0]} ${parts[1][0]}.`;
    return `${parts[0]} ${parts[1][0]}. ${parts[2][0]}.`;
};

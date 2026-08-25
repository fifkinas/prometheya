/**
 * «1 наклейка», «2 наклейки», «5 наклейок».
 *
 * Ukrainian picks one of three forms by the last digit, with the teens as the
 * exception that catches everybody: 11 through 14 take the many-form even
 * though they end in 1..4. A screen that counts in one form for every number
 * announces «1 наклейок», which is how this was first noticed.
 *
 * It lives here rather than next to its first caller because a component file
 * cannot export it without costing fast refresh — and the answer to that is a
 * module, not a second copy of the rule in every screen that counts something.
 */
export const plural = (n: number, one: string, few: string, many: string): string => {
    const teens = n % 100;
    if (teens >= 11 && teens <= 14) return many;
    const last = n % 10;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
};

import React from 'react';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
    variant?: 'primary' | 'secondary' | 'danger' | 'success' | 'outline' | 'ghost';
    size?: 'sm' | 'md' | 'lg' | 'xl' | 'icon'; // 🔥 ДОБАВЛЕН xl
    isLoading?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
    ({ className = '', variant = 'primary', size = 'md', isLoading = false, disabled, children, ...props }, ref) => {

        const baseStyles = "inline-flex items-center justify-center font-black uppercase tracking-wider transition-all duration-200 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed outline-none focus:outline-none focus:ring-0";

        const variants = {
            primary: "bg-[#eab308] text-black hover:bg-[#facc15] shadow-[0_0_15px_rgba(234,179,8,0.1)] active:scale-[0.98]",
            success: "bg-[#10b981] text-black hover:bg-[#059669] shadow-[0_0_15px_rgba(16,185,129,0.1)] active:scale-[0.98]",
            danger: "bg-[#ef4444] text-white hover:bg-[#dc2626] shadow-[0_0_15px_rgba(239,68,68,0.1)] active:scale-[0.98]",
            secondary: "bg-[#27272a] text-white hover:bg-[#3f3f46] border border-[#3f3f46] active:scale-[0.98]",
            outline: "bg-transparent text-[#a1a1aa] border border-[#3f3f46] hover:border-[#eab308] hover:text-[#eab308] hover:shadow-[0_0_15px_rgba(234,179,8,0.05)] active:scale-[0.98]",
            ghost: "bg-transparent text-[#a1a1aa] hover:text-white border-none active:scale-[0.98]"
        };

        const sizes = {
            sm: "px-4 h-[36px] text-sm rounded-xl",
            md: "px-6 h-[44px] text-base rounded-2xl",
            lg: "px-8 h-[56px] text-lg rounded-[20px] w-full",
            xl: "px-10 h-[72px] text-xl rounded-[24px] w-full", // 🔥 ДОБАВЛЕН xl
            icon: "w-[44px] h-[44px] rounded-full text-xl"
        };

        const combinedClasses = `${baseStyles} ${variants[variant]} ${sizes[size]} ${className}`;

        return (
            <button
                ref={ref}
                disabled={disabled || isLoading}
                className={combinedClasses}
                {...props}
            >
                {isLoading ? <span className="animate-spin">⏳</span> : children}
            </button>
        );
    }
);

Button.displayName = 'Button';
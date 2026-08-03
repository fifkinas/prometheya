import React from 'react';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
    variant?: 'primary' | 'secondary' | 'danger' | 'success' | 'outline' | 'ghost';
    size?: 'sm' | 'md' | 'lg' | 'icon';
    isLoading?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
    ({
         className = '',
         variant = 'primary',
         size = 'md',
         isLoading = false,
         disabled,
         children,
         ...props
     }, ref) => {

        // 1. БАЗОВЫЕ СТИЛИ: Отключаем стандартные обводки, делаем текст жирным, добавляем анимацию нажатия
        const baseStyles = "inline-flex items-center justify-center font-black uppercase tracking-wider transition-all duration-200 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed outline-none focus:outline-none focus:ring-0";

        // 2. ВАРИАНТЫ: Возвращаем все твои цвета, но с дорогим свечением и без грубых рамок
        const variants = {
            primary: "bg-[#eab308] text-black hover:bg-[#facc15] shadow-[0_0_15px_rgba(234,179,8,0.15)] active:scale-[0.98]",
            success: "bg-[#10b981] text-white hover:bg-[#059669] shadow-[0_0_15px_rgba(16,185,129,0.15)] active:scale-[0.98]",
            danger: "bg-[#ef4444] text-white hover:bg-[#dc2626] shadow-[0_0_15px_rgba(239,68,68,0.15)] active:scale-[0.98]",
            secondary: "bg-[#27272a] text-white hover:bg-[#3f3f46] border border-[#3f3f46] active:scale-[0.98]",
            outline: "bg-transparent text-[#a1a1aa] border border-[#3f3f46] hover:border-[#eab308] hover:text-[#eab308] hover:shadow-[0_0_15px_rgba(234,179,8,0.1)] active:scale-[0.98]",
            ghost: "bg-transparent text-[#a1a1aa] hover:text-white border-none active:scale-[0.98]"
        };

        // 3. РАЗМЕРЫ: Округляем до таблетки (rounded-full) и настраиваем правильные отступы ("воздух")
        const sizes = {
            sm: "px-4 py-2 text-sm rounded-full",
            md: "px-6 py-3 text-base rounded-full",
            lg: "px-8 py-5 text-xl rounded-full w-full max-w-[400px]",
            icon: "w-[50px] h-[50px] rounded-full text-2xl"
        };

        const combinedClasses = `${baseStyles} ${variants[variant]} ${sizes[size]} ${className}`;

        return (
            <button
                ref={ref}
                disabled={disabled || isLoading}
                className={combinedClasses}
                {...props}
            >
                {isLoading ? (
                    <span className="flex items-center gap-2">
                        <span className="animate-spin">⏳</span> ОБРОБКА...
                    </span>
                ) : (
                    children
                )}
            </button>
        );
    }
);

Button.displayName = 'Button';
import React from 'react';

// Описываем все возможные пропсы нашей кнопки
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

        // Базовые стили, которые есть у ВСЕХ кнопок
        const baseStyles = "inline-flex items-center justify-center font-bold uppercase transition-all duration-200 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

        // Стили для разных ВАРИАНТОВ (цвета, фоны, бордеры)
        const variants = {
            primary: "bg-[#eab308] text-black hover:bg-[#facc15] shadow-md hover:shadow-lg active:scale-95",
            success: "bg-[#10b981] text-white hover:bg-[#059669] shadow-md hover:shadow-lg active:scale-95",
            danger: "bg-[#ef4444] text-white hover:bg-[#dc2626] shadow-md hover:shadow-lg active:scale-95",
            secondary: "bg-[#27272a] text-white hover:bg-[#3f3f46] border border-[#3f3f46] active:scale-95",
            outline: "bg-transparent text-[#a1a1aa] border border-[#3f3f46] hover:border-[#eab308] hover:text-[#eab308] active:scale-95",
            ghost: "bg-transparent text-[#71717a] hover:text-white border-none active:scale-95"
        };

        // Стили для разных РАЗМЕРОВ
        const sizes = {
            sm: "px-3 py-1.5 text-sm rounded-lg",
            md: "px-5 py-2.5 text-base rounded-xl",
            lg: "px-8 py-4 text-lg rounded-2xl w-full max-w-[400px]",
            icon: "w-[50px] h-[50px] rounded-full text-2xl" // Для кнопок + и -
        };

        // Собираем итоговый класс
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
                        <span className="animate-spin">⏳</span> Завантаження...
                    </span>
                ) : (
                    children
                )}
            </button>
        );
    }
);

Button.displayName = 'Button';
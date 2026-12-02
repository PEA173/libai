# backend/app/services/trope_evolution_calculator.py

import logging

logger = logging.getLogger("app")

class TropeEvolutionCalculator:
    """
    V10.5 算法层：套路流行速度与爆发加速度计算引擎
    """
    @staticmethod
    def calculate_kinematics(frequencies: list[tuple[str, int]]) -> tuple[float, float]:
        """
        根据历史时序快照频次，计算套路的流行速度 v 和加速度 a
        frequencies: 格式为 [(分析日期, 渗透数量), ...]，按时间由远及近排序的元组列表
        """
        if len(frequencies) < 2:
            return 0.0, 0.0
            
        # 1. 提取时序渗透数值
        y = [count for _, count in frequencies]
        
        # 2. 计算流行速度 v：一阶差分 (当前快照渗透数 - 上一个快照渗透数)
        velocity = float(y[-1] - y[-2])
        
        # 3. 计算爆发加速度 a：二阶差分 (当前速度 - 上一轮速度)
        acceleration = 0.0
        if len(frequencies) >= 3:
            prev_velocity = y[-2] - y[-3]
            acceleration = float(velocity - prev_velocity)
            
        return round(velocity, 2), round(acceleration, 2)

# retrieval_scheduler.py
import asyncio
import time
from typing import List, Dict, Any, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict

from models import RetrievalTask, RetrievalResult, RetrievalType
from rag_engine import OllamaRAG


class RetrievalScheduler:
    """
    检索调度器 - 管理多个检索任务的执行
    
    功能：
    1. 任务去重合并
    2. 优先级排序
    3. 并行/串行执行
    4. 依赖管理
    """
    
    def __init__(self, rag_engine: OllamaRAG, max_parallel: int = 5):
        self.rag_engine = rag_engine
        self.max_parallel = max_parallel
    
    def _deduplicate_tasks(self, tasks: List[RetrievalTask]) -> List[RetrievalTask]:
        """去重合并相似任务"""
        # 按查询内容去重
        query_map = {}
        
        for task in tasks:
            key = f"{task.query}_{task.spec_code}"
            if key not in query_map:
                query_map[key] = task
            else:
                # 合并依赖
                query_map[key].depends_on.extend(task.depends_on)
        
        return list(query_map.values())
    
    def _sort_by_priority(self, tasks: List[RetrievalTask]) -> List[RetrievalTask]:
        """按优先级排序"""
        return sorted(tasks, key=lambda t: t.priority)
    
    def _build_dependency_graph(self, tasks: List[RetrievalTask]) -> Dict[str, List[str]]:
        """构建依赖图"""
        graph = defaultdict(list)
        task_ids = {t.task_id for t in tasks}
        
        for task in tasks:
            for dep in task.depends_on:
                if dep in task_ids:
                    graph[dep].append(task.task_id)
        
        return graph
    
    def _topological_sort(self, tasks: List[RetrievalTask], 
                           graph: Dict[str, List[str]]) -> List[List[RetrievalTask]]:
        """拓扑排序，返回分层任务列表"""
        task_map = {t.task_id: t for t in tasks}
        in_degree = defaultdict(int)
        
        # 计算入度
        for task in tasks:
            for dep in task.depends_on:
                if dep in task_map:
                    in_degree[task.task_id] += 1
        
        # 分层BFS
        levels = []
        remaining = set(task_map.keys())
        
        while remaining:
            # 找出所有入度为0的任务
            level = [task_map[tid] for tid in remaining if in_degree[tid] == 0]
            if not level:
                # 有循环依赖，直接返回所有剩余任务
                levels.append([task_map[tid] for tid in remaining])
                break
            
            levels.append(level)
            
            # 移除这些任务，减少依赖它们的任务的入度
            for task in level:
                remaining.remove(task.task_id)
                for dependent in graph.get(task.task_id, []):
                    if dependent in in_degree:
                        in_degree[dependent] -= 1
        
        return levels
    
    def _execute_single_task(self, task: RetrievalTask) -> RetrievalResult:
        """执行单个检索任务"""
        start_time = time.time()
        
        try:
            # 根据检索类型执行不同的检索策略
            if task.retrieval_type == RetrievalType.SPEC_CODE and task.spec_code:
                # 规范编号精确检索
                query = f"{task.spec_code} {task.query}"
                chunks = self.rag_engine.hybrid_search(query, top_k=task.top_k)
            elif task.retrieval_type == RetrievalType.KEYWORD:
                # 关键词检索（提高BM25权重）
                chunks = self.rag_engine.hybrid_search(
                    task.query, 
                    top_k=task.top_k,
                    vector_weight=0.3,  # 降低向量权重
                    bm25_weight=0.7     # 提高BM25权重
                )
            else:
                # 默认混合检索
                chunks = self.rag_engine.hybrid_search(task.query, top_k=task.top_k)
            
            # 转换格式
            result_chunks = [
                (chunk.content, chunk.metadata, score)
                for chunk, score in chunks
            ]
            
            elapsed = time.time() - start_time
            
            return RetrievalResult(
                task_id=task.task_id,
                success=True,
                chunks=result_chunks,
                elapsed_time=elapsed
            )
            
        except Exception as e:
            elapsed = time.time() - start_time
            return RetrievalResult(
                task_id=task.task_id,
                success=False,
                chunks=[],
                error=str(e),
                elapsed_time=elapsed
            )
    
    def _execute_tasks_parallel(self, tasks: List[RetrievalTask]) -> List[RetrievalResult]:
        """并行执行任务"""
        results = []
        
        with ThreadPoolExecutor(max_workers=self.max_parallel) as executor:
            future_to_task = {
                executor.submit(self._execute_single_task, task): task
                for task in tasks
            }
            
            for future in as_completed(future_to_task):
                try:
                    result = future.result(timeout=30)
                    results.append(result)
                except Exception as e:
                    task = future_to_task[future]
                    results.append(RetrievalResult(
                        task_id=task.task_id,
                        success=False,
                        chunks=[],
                        error=str(e)
                    ))
        
        return results
    
    def schedule(self, tasks: List[RetrievalTask]) -> Dict[str, RetrievalResult]:
        """
        调度执行所有检索任务
        
        返回：task_id -> RetrievalResult 的映射
        """
        if not tasks:
            return {}
        
        print(f"\n📋 检索调度器开始")
        print(f"   总任务数: {len(tasks)}")
        
        # 1. 去重合并
        deduped_tasks = self._deduplicate_tasks(tasks)
        print(f"   去重后: {len(deduped_tasks)}")
        
        # 2. 按优先级排序
        sorted_tasks = self._sort_by_priority(deduped_tasks)
        
        # 3. 构建依赖图并分层
        graph = self._build_dependency_graph(sorted_tasks)
        levels = self._topological_sort(sorted_tasks, graph)
        print(f"   依赖层级: {len(levels)}")
        
        # 4. 逐层执行
        all_results = {}
        
        for level_idx, level_tasks in enumerate(levels):
            print(f"   执行第 {level_idx + 1} 层，{len(level_tasks)} 个任务")
            
            # 并行执行当前层
            level_results = self._execute_tasks_parallel(level_tasks)
            
            for result in level_results:
                all_results[result.task_id] = result
                status = "✅" if result.success else "❌"
                print(f"     {status} {result.task_id}: {result.elapsed_time:.2f}s")
        
        print(f"   调度完成，成功: {sum(1 for r in all_results.values() if r.success)}/{len(all_results)}")
        
        return all_results
    
    def schedule_by_chapter(self, chapters_tasks: Dict[str, List[RetrievalTask]]) -> Dict[str, Dict[str, RetrievalResult]]:
        """
        按章节分组调度
        
        chapters_tasks: {chapter_id: [tasks]}
        返回：{chapter_id: {task_id: result}}
        """
        results_by_chapter = {}
        
        for chapter_id, tasks in chapters_tasks.items():
            print(f"\n📖 处理章节: {chapter_id}")
            results = self.schedule(tasks)
            results_by_chapter[chapter_id] = results
        
        return results_by_chapter
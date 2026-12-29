# chapter_generator.py
import re
from typing import Dict, List, Any, Optional
from datetime import datetime

from models import ChapterSpec, ChapterContext, RetrievalResult
from rag_engine import OllamaRAG


class ChapterGenerator:
    """
    章节生成器 - 基于独立的检索结果为每个章节生成内容
    
    每个章节拥有独立的上下文，避免规范混淆
    """
    
    def __init__(self, rag_engine: OllamaRAG):
        self.rag_engine = rag_engine
    
    def _build_chapter_context_prompt(self, 
                                       chapter: ChapterSpec,
                                       retrieval_results: List[RetrievalResult],
                                       additional_context: str = "") -> str:
        """构建章节生成用的提示词"""
        
        # 收集该章节的所有检索结果
        context_parts = []
        
        for result in retrieval_results:
            if not result.success:
                continue
            
            for content, metadata, score in result.chunks:
                source = metadata.get('source', '未知来源')
                # 提取规范编号
                import re
                spec_match = re.search(r'(GB\s*\d+[-–]\d+)', content)
                if spec_match:
                    source = f"{spec_match.group(1)} - {source}"
                
                context_parts.append(
                    f"[来源: {source}] (相关度: {score:.2f})\n{content}"
                )
        
        context = "\n\n---\n\n".join(context_parts) if context_parts else "无相关规范内容"
        
        prompt = f"""你是一个专业的工程设计规范咨询专家。请基于【参考规范】中的内容，生成【章节内容】。

【严格要求-必须遵守】
1. 表格中的空白单元格必须从【参考规范】中提取数值填充
2. 每个填充的数值后面必须用方括号标注规范来源，格式：[规范编号 条文号]
3. 如果检索结果中没有明确数值，标注"未找到"并说明原因
4. 不要使用模板中可能存在的旧数值，始终使用检索结果

【输出格式要求】
- 每个技术参数后面紧跟规范依据
- 表格中需要增加"规范依据"列
- 示例：阳台栏杆高度不应小于1.1m [GB 50096-2011 第6.1.2条]

【参考规范】
{context}

【章节标题】
{chapter.title}

【章节内容要求】
{chapter.template_after.replace('{{RETRIEVE_RESULT}}', '请根据参考规范生成此部分内容，每条都要标注来源')}
【额外上下文】
{additional_context}

请生成该章节的专业内容，每条要求必须标注来源："""
        
        return prompt
    
    def _build_calculation_prompt(self, 
                                   chapter: ChapterSpec,
                                   retrieval_results: List[RetrievalResult]) -> str:
        """构建计算提示词"""
        
        # 提取计算参数（从chapter.template_after或额外配置）
        calc_prompt = f"""请根据以下规范内容进行计算：

规范依据：
{self._extract_context_for_prompt(retrieval_results)}

计算要求：
{chapter.template_after}

请输出：
1. 计算公式及依据
2. 计算过程
3. 计算结果
4. 是否符合规范要求"""
        
        return calc_prompt
    
    def _build_validation_prompt(self,
                                  chapter: ChapterSpec,
                                  retrieval_results: List[RetrievalResult]) -> str:
        """构建验证提示词"""
        
        val_prompt = f"""请检查以下设计是否符合规范要求：

规范内容：
{self._extract_context_for_prompt(retrieval_results)}

设计要求：
{chapter.template_after}

请输出JSON格式：
{{"is_compliant": true/false, "issues": ["问题1", "问题2"], "suggestions": ["建议1", "建议2"]}}"""
        
        return val_prompt
    
    def _extract_context_for_prompt(self, retrieval_results: List[RetrievalResult]) -> str:
        """提取检索结果用于提示词"""
        context_parts = []
        
        for result in retrieval_results:
            if not result.success:
                continue
            
            for content, metadata, score in result.chunks:
                source = metadata.get('source', '未知来源')
                context_parts.append(f"[{source}]\n{content[:800]}")
        
        return "\n\n---\n\n".join(context_parts)
    
    def _generate_with_ollama(self, prompt: str, max_tokens: int = 1000) -> str:
        """调用Ollama生成内容"""
        try:
            import requests
            
            response = requests.post(
                f"{self.rag_engine.ollama_host}/api/generate",
                json={
                    "model": self.rag_engine.ollama_model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.1,
                        "num_predict": max_tokens
                    }
                },
                timeout=60
            )
            
            if response.status_code == 200:
                return response.json().get('response', '生成失败')
            else:
                return f"生成失败: {response.status_code}"
                
        except Exception as e:
            return f"生成失败: {e}"
    
    def generate_chapter(self,
                         chapter: ChapterSpec,
                         retrieval_results: List[RetrievalResult],
                         project_name: str = "") -> ChapterContext:
        """为单个章节生成内容"""
        
        print(f"   📝 生成章节: {chapter.title}")
        
        # 创建章节上下文
        context = ChapterContext(
            chapter_id=chapter.chapter_id,
            chapter_title=chapter.title,
            retrieval_results=retrieval_results
        )
        
        # 1. 生成主要内容
        main_prompt = self._build_chapter_context_prompt(
            chapter, 
            retrieval_results,
            f"项目名称: {project_name}"
        )
        context.generated_content = self._generate_with_ollama(main_prompt, 1500)
        
        # 2. 如果需要计算
        if chapter.requires_calculation:
            print(f"      🔢 执行计算...")
            calc_prompt = self._build_calculation_prompt(chapter, retrieval_results)
            context.calculation_result = self._generate_with_ollama(calc_prompt, 800)
            # 将计算结果合并到内容中
            context.generated_content += f"\n\n## 计算结果\n\n{context.calculation_result}"
        
        # 3. 如果需要验证
        if chapter.requires_validation:
            print(f"      ✓ 执行合规性检查...")
            val_prompt = self._build_validation_prompt(chapter, retrieval_results)
            val_result = self._generate_with_ollama(val_prompt, 500)
            # 尝试解析JSON
            import json
            import re
            json_match = re.search(r'\{.*\}', val_result, re.DOTALL)
            if json_match:
                try:
                    context.validation_result = json.loads(json_match.group())
                    # 将验证结果合并到内容中
                    if not context.validation_result.get('is_compliant', True):
                        context.generated_content += f"\n\n## 合规性提示\n\n⚠️ 存在不符合项，请检查。"
                except:
                    pass
        
        print(f"      ✅ 生成完成 ({len(context.generated_content)} 字符)")
        
        return context
    
    def generate_all_chapters(self,
                              chapters: List[ChapterSpec],
                              results_by_chapter: Dict[str, Dict[str, RetrievalResult]],
                              project_name: str = "") -> Dict[str, ChapterContext]:
        """生成所有章节"""
        
        contexts = {}
        
        for chapter in chapters:
            # 获取该章节的检索结果
            chapter_results = results_by_chapter.get(chapter.chapter_id, {})
            retrieval_results = list(chapter_results.values())
            
            # 生成章节
            context = self.generate_chapter(chapter, retrieval_results, project_name)
            contexts[chapter.chapter_id] = context
        
        return contexts
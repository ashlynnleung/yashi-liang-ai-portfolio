# report_generator.py
from typing import Dict, Any, List, Optional
from datetime import datetime

from models import TemplateSpec, ReportContext, ChapterContext
from template_manager import TemplateManager
from retrieval_scheduler import RetrievalScheduler
from chapter_generator import ChapterGenerator
from rag_engine import OllamaRAG
from report_exporter import ReportExporter


class ReportGenerator:
    """
    报告生成器 - 模板驱动的内容生成
    
    核心流程：
    1. 加载模板规格
    2. 解析模板，提取所有检索任务
    3. 调度执行检索（并行+依赖管理）
    4. 为每个章节独立生成内容
    5. 组装最终报告
    """
    
    def __init__(self, 
                 rag_engine: OllamaRAG,
                 template_manager: TemplateManager):
        self.rag_engine = rag_engine
        self.template_manager = template_manager
        self.retrieval_scheduler = RetrievalScheduler(rag_engine)
        self.chapter_generator = ChapterGenerator(rag_engine)
    
    def generate(self, 
                 template_name: str, 
                 project_name: str = "",
                 output_formats: list = None,
                 custom_params: Optional[Dict] = None) -> Dict[str, Any]:
        """
        生成报告
        
        参数：
        - template_name: 模板名称
        - project_name: 项目名称
        - output_formats: 输出格式，如 ["docx", "pptx"]，默认 ["md", "docx"]
        - custom_params: 自定义参数
        
        返回：
        - 包含报告内容和文件路径的字典
        """
        print(f"\n{'='*60}")
        print(f"📄 开始生成报告")
        print(f"   模板: {template_name}")
        print(f"   项目: {project_name or '未指定'}")
        print(f"{'='*60}")
        
        # 1. 加载模板规格
        template_spec = self.template_manager.load_template(template_name)
        if not template_spec:
            return {"error": f"模板 {template_name} 不存在"}
        
        print(f"\n📋 模板信息:")
        print(f"   描述: {template_spec.description}")
        print(f"   章节数: {len(template_spec.chapters)}")
        
        # 2. 收集所有检索任务，按章节分组
        tasks_by_chapter = {}
        all_tasks = []
        
        for chapter in template_spec.chapters:
            tasks_by_chapter[chapter.chapter_id] = chapter.retrieval_tasks
            all_tasks.extend(chapter.retrieval_tasks)
        
        print(f"\n🔍 检索任务统计:")
        print(f"   总任务数: {len(all_tasks)}")
        for chap_id, tasks in tasks_by_chapter.items():
            print(f"   - {chap_id}: {len(tasks)} 个任务")
        
        # 3. 调度执行检索（按章节分组）
        retrieval_results_by_chapter = {}
        
        for chapter_id, tasks in tasks_by_chapter.items():
            print(f"\n📖 处理章节: {chapter_id}")
            results = self.retrieval_scheduler.schedule(tasks)
            retrieval_results_by_chapter[chapter_id] = results
        
        # 4. 生成各章节内容
        print(f"\n✍️ 生成章节内容:")
        chapter_contexts = self.chapter_generator.generate_all_chapters(
            chapters=template_spec.chapters,
            results_by_chapter=retrieval_results_by_chapter,
            project_name=project_name
        )
        
        # 5. 构建报告上下文
        report_context = ReportContext(
            template_name=template_name,
            project_name=project_name or "设计项目",
            generated_at=datetime.now().isoformat(),
            chapters=chapter_contexts,
            metadata=custom_params or {}
        )
        
        # 6. 渲染最终报告
        print(f"\n🎨 渲染最终报告...")
        final_report = self.template_manager.render_report(template_name, report_context)
        
        # 导出报告
        exporter = ReportExporter(self.rag_engine.report_output_dir)
        
        # 确定输出格式
        if output_formats is None:
            output_formats = ["md", "docx"]  # 默认生成 Word
        
        report_name = f"{template_name}"
        
        export_results = exporter.export(
            markdown_content=final_report,
            report_name=report_name,
            formats=output_formats
        )
        
        return {
            "success": True,
            "report_path": export_results,
            "template_name": template_name,
            "project_name": project_name,
            "chapter_count": len(chapter_contexts),
            "retrieval_tasks_count": len(all_tasks)
        }
    
    def preview_template(self, template_name: str) -> Dict:
        """预览模板信息（不执行检索）"""
        template_spec = self.template_manager.load_template(template_name)
        if not template_spec:
            return {"error": f"模板 {template_name} 不存在"}
        
        return self.template_manager.get_template_info(template_name)
    
    def list_templates(self) -> List[str]:
        """列出所有模板"""
        return self.template_manager.list_templates()
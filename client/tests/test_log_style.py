import unittest

from app.ui.log_style import ERROR_TAG, SUCCESS_TAG, log_tags


class LogStyleTests(unittest.TestCase):
    def test_deliveries_and_model_success_are_green(self):
        for message in (
            '主题海报已交付：海报.jpg',
            '分镜工程图已生成：index.html',
            '交付内容已完成：8 集',
            '第1集：切片完成 6/6 段',
            '海报主题帧视觉筛选：模型调用成功；调用模型：后台内置 · MiniMax · MiniMax-M3.1-Flash',
            '海报主题帧视觉筛选：第 1 次重试成功',
        ):
            with self.subTest(message=message):
                self.assertEqual(log_tags(message), (SUCCESS_TAG,))

    def test_failure_takes_precedence_and_attempt_is_neutral(self):
        self.assertEqual(log_tags('海报生成失败（已交付备用海报）'), (ERROR_TAG,))
        self.assertEqual(log_tags('海报主题帧视觉筛选：视觉分析调用 MiniMax-M3.1-Flash'), ())


if __name__ == '__main__':
    unittest.main()

# -*- coding: utf-8 -*-
"""Минимальный интерфейс: ввод -> обработчик -> вывод.

Запуск: gradio gradio_app.py
"""
import gradio as gr

from llm import generate_shopping_list

PEOPLE_OPTIONS = ["1", "2", "4", "6"]
FORMAT_OPTIONS = ["Список продуктов", "Список + шаги"]


def run(dish: str, people: str, answer_format: str) -> str:
    """Связка UI и обработчика. Вся логика — в модуле llm."""
    return generate_shopping_list(dish, people, answer_format)


with gr.Blocks(title="Список покупок по блюду") as demo:
    gr.Markdown("## Список покупок по блюду")
    with gr.Row():
        with gr.Column():
            dish = gr.Textbox(
                lines=3,
                label="Что приготовить",
                placeholder="Например: борщ на мясном бульоне",
            )
            people = gr.Dropdown(
                choices=PEOPLE_OPTIONS, value="2", label="На сколько человек"
            )
            answer_format = gr.Dropdown(
                choices=FORMAT_OPTIONS, value=FORMAT_OPTIONS[0], label="Формат ответа"
            )
            button = gr.Button("Сгенерировать список покупок")
        with gr.Column():
            output = gr.Textbox(lines=15, label="Результат")

    button.click(run, inputs=[dish, people, answer_format], outputs=output)

if __name__ == "__main__":
    demo.launch()

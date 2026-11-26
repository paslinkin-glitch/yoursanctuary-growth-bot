# Студийные фоны: источники и лицензия

Шесть фотографий взяты с **Pexels** по
[Pexels License](https://www.pexels.com/license/): бесплатно для коммерческого
и некоммерческого использования, атрибуция не обязательна. Указана для
прозрачности происхождения.

| Файл | Автор | Страница |
| --- | --- | --- |
| `01-dark-desk.jpg` | Semiha | https://www.pexels.com/photo/34524098/ |
| `02-night-bedroom.jpg` | Ron Lach | https://www.pexels.com/photo/10461518/ |
| `03-hand-phone.jpg` | Rüveyda Arvasi | https://www.pexels.com/photo/8037480/ |
| `04-frosted-glass.jpg` | Ánh Đặng | https://www.pexels.com/photo/34313659/ |
| `05-dark-marble.jpg` | kaboompics.com | https://www.pexels.com/photo/6634136/ |
| `06-still-life-shadows.jpg` | Joaquin Carfagna | https://www.pexels.com/photo/13184032/ |

## Как обрабатываются

Оригиналы не публикуются: `studio_compositor._tone_scene()` приводит каждое
фото к палитре Yoursanctuary — чёрная точка `#070709`, свет `#D6C7B2`,
промежуточный тёплый графит, — затем добавляет виньетку, плёночное зерно и
янтарный ключевой свет. Готовый дуотон кэшируется в `assets/scenes/toned/`
(каталог в `.gitignore`).

Файлы скачаны в разрешении до 2000 px по длинной стороне и пережаты в JPEG
(quality 84–85, progressive) для компактности репозитория.

Use your image generation tool exactly once to create one square 1024x1024 sprite sheet for a text roguelike game.

If you hand this to an image-generator subagent, begin its prompt with this rule, word for word: "Call the image tool exactly once. The first image is final, even with flaws. Never edit, refine, or regenerate it, because every image uses up a small quota. If the tool returns an error, stop and report it."

{{sheet}}

After the image is created, reply with only: done

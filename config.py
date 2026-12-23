# Global Configuration for Phantom Editor

# {resources} is the RESOURCES section built from metadata.json "resources" (a "RESOURCES" heading,
# one "key: url" line per resource, then a blank line), or "" when the video links nothing.
# It sits flush against TIMESTAMPS so an empty section leaves no extra blank lines.
# No full stop after the phantom-editor link: YouTube would pull the ")" into the link and break it.
DESCRIPTION_TEMPLATE = """Book a call: https://calendly.com/itshassanaziz/discuss-a-project

==== ==== ====

WHAT'S THIS VIDEO ABOUT?
{video_description}

Like, subscribe, & leave me a comment if you have a specific request. Thanks.

==== ==== ====

{resources}TIMESTAMPS
{timestamps}

WATCH THESE NEXT
{recommended}

==== ==== ====

WHY LISTEN TO ME?
Hey everyone, I'm Hassan. I run an AI automation and software development agency at hassandev.me. Few recent cool achievements. Helped a landscaping company generate $430k CAD quotes in 90 days (https://www.hassandev.me/work/mastersealer) and built AI-powered content creation automations that personally save me 30-40 hrs per week (https://www.hassandev.me/work/phantom-editor) I also enjoy making content and sharing what I learn with the world. I love to yap on YouTube, as you can see. I'm very active here, and on X, so if you want to reach out to me, leave a comment or DM me on X. 


MY LINKS

AI Automation: https://www.hassandev.me/services/ai-automation
Portfolio: https://www.hassandev.me/work
YouTube: https://www.youtube.com/@itshassanaziz?sub_confirmation=1
My Book: https://www.hassandev.me/designing-websites
X / Twitter: https://x.com/intent/user?screen_name=nothassanaziz
Instagram: https://www.instagram.com/hassansdev/
LinkedIn: https://www.linkedin.com/in/hassan-aziz-web
"""

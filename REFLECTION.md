# Reflection

## What I learned

I didn't know you could wrap the files an agent reads in a tag like `<file_content>`, tell the model it is data and not instructions, and get some protection against prompt injection. It only lowers the risk, so the agent also has no tool that can write or run anything.

Hiding a secret can confuse the model. It saw the same `[REDACTED]` label on the token secret and on the user passwords, and one report said they were probably the same value.

The budget has to be checked before each call, because afterwards the money is already spent.

`openrouter/free` can pick a different model for every call. Until I logged which one answered, I couldn't really compare runs.

## What I got wrong first

My reports were hard to read, about 1,080 words in long blocks. I had told the agent what to find but never who would read it. A short style guide in the prompt cut them to about 460 words, and they still found every issue I had planted.

In my test project, any logged-in user could read or delete another user's notes. The free model missed this bug three times, and I assumed it was too weak. The problem was my prompt. The agent first maps the project and then writes its findings. I added the question "whose data can this user reach?" to the findings step, but it helped only sometimes, because by then the model had already decided the route was safe. When I moved the question to the mapping step, the same model found the bug in all three runs.

## What I would do differently

I tuned the final prompt on one small Node.js project, so I only know that it works there. Next time I would run several versions of the system prompt on a few projects in different languages, and compare the results before choosing one.

import asyncio
import nest_asyncio

nest_asyncio.apply()

from add import main
from storage import main

if __name__ == "__main__":
    asyncio.run(main())

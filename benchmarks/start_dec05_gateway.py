"""Start the local benchmark proxy with a masked, memory-only provider key."""
import getpass
import os
import runpy

if __name__=='__main__':
    os.environ['ANT_SWARM_DEEPSEEK_KEY']=getpass.getpass('DeepSeek API key: ')
    runpy.run_module('benchmarks.dec05_gateway',run_name='__main__')

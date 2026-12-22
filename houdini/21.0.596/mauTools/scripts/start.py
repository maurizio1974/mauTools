import hou
import sys

dds = [
	'/home/users/m.giglioli/houdini21.0/custom_tools/mauTools/scripts',
	'/home/users/m.giglioli/houdini21.0/scripts']
for dd in dds:
	if dd not in sys.path:
		sys.path.append(dd)

# hou.ui.displayMessage('make sure to show\ncheck camera\ncheck frame range')
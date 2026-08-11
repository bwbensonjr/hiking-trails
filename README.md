# Hiking Trails 

Resources for mapping hiking trails

## National Forest Trails Dataset

This large shapefile dataset contains GIS lines for every trail in the USDA National Forest system.

- Source web page: https://data.fs.usda.gov/geodata/edw/datasets.php
- Source shapefile URL: https://data.fs.usda.gov/geodata/edw/edw_resources/shp/Trans_Trail_NFS_Publish.zip
- Metadata URL: https://data.fs.usda.gov/geodata/edw/edw_resources/meta/Trans_Trail_NFS_Publish.xml
- ArcGIS Map view: https://www.arcgis.com/apps/mapviewer/index.html?url=https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_TrailNFSPublish_01/MapServer&source=sd

Goal: Make the trails listed in `input/Trans_Trail_NFS_Publish/S_USA.Trans_Trail_NFS_Publish.shp` available for browsing and inclusion in trail map viewers focusing on the National Forests in New Hampshire and Maine.

## Browser for New Hampshire and Maine Trails 

We have created [a web-based tool](https://bwbensonjr.github.io/hiking-trails/)
that provides a table with all of the National Forest trails in New
Hampshire and Maine with some associated metadata.

[![The trail browser showing 26 trails selected by dragging a rectangle over the
Presidential Range, drawn on a topographic map above the matching table
rows](images/trail-browser-selected-area.png)](https://bwbensonjr.github.io/hiking-trails/)

*A rectangle drawn over the Presidential Range selects the 26 trails that
overlap it. Each is drawn on the map and marked in the table, shown here
narrowed to the selection.*

- Selecting a trail shows it on an interactive topographic map.
- Alternatively, you can select a rectangle on the map and the
  application will select all of the trails that overlap with that
  rectangular region.
- Trails can also be de-selected by clicking on the trail in the table.
- Each trail has a downloadable GeoJSON link.



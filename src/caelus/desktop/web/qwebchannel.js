"use strict";

var QWebChannelMessageTypes = {
    signal: 1,
    propertyUpdate: 2,
    init: 3,
    idle: 4,
    debug: 5,
    invokeMethod: 6,
    connectToSignal: 7,
    disconnectFromSignal: 8,
    setProperty: 9,
    response: 10
};

var QWebChannel = function(transport, initCallback) {
    if (typeof transport !== "object" || typeof transport.send !== "function") {
        console.error("The QWebChannel requires a transport object. Receiver is not initialized.");
        return;
    }

    var channel = this;
    this.transport = transport;

    this.send = function(data) {
        if (typeof data !== "string") {
            data = JSON.stringify(data);
        }
        channel.transport.send(data);
    };

    this.transport.onmessage = function(message) {
        var data = message.data;
        if (typeof data === "string") {
            data = JSON.parse(data);
        }
        channel.handleMessage(data);
    };

    this.execCallbacks = {};
    this.execId = 0;
    this.objects = {};

    this.handleMessage = function(message) {
        switch (message.type) {
            case QWebChannelMessageTypes.signal:
                channel.handleSignal(message);
                break;
            case QWebChannelMessageTypes.response:
                channel.handleResponse(message);
                break;
            case QWebChannelMessageTypes.propertyUpdate:
                channel.handlePropertyUpdate(message);
                break;
            default:
                console.error("Invalid message type received: ", message.type);
                break;
        }
    };

    this.handleResponse = function(message) {
        if (!message.hasOwnProperty("id")) {
            console.error("Invalid response message received: ", JSON.stringify(message));
            return;
        }
        channel.execCallbacks[message.id](message.data);
        delete channel.execCallbacks[message.id];
    };

    this.handleSignal = function(message) {
        var object = channel.objects[message.object];
        if (object) {
            object.signalEmitted(message.signal, message.args);
        } else {
            console.warn("Unhandled signal: " + message.object + "::" + message.signal);
        }
    };

    this.handlePropertyUpdate = function(message) {
        for (var i in message.data) {
            var data = message.data[i];
            var object = channel.objects[data.object];
            if (object) {
                object.propertyUpdate(data.signals, data.properties);
            } else {
                console.warn("Unhandled property update: " + data.object + "::" + data.signal);
            }
        }
        channel.exec({type: QWebChannelMessageTypes.idle});
    };

    this.exec = function(data, callback) {
        if (!callback) {
            channel.send(data);
            return;
        }
        if (channel.execId === Number.MAX_VALUE) {
            channel.execId = Number.MIN_VALUE;
        }
        if (data.hasOwnProperty("id")) {
            console.error("Cannot exec data with pre-existing id: " + JSON.stringify(data));
            return;
        }
        var id = ++channel.execId;
        this.execCallbacks[id] = callback;
        data.id = id;
        channel.send(data);
    };

    this.exec({type: QWebChannelMessageTypes.init}, function(data) {
        for (var objectName in data) {
            var object = new QObject(objectName, data[objectName], channel);
        }
        for (var name in channel.objects) {
            channel.objects[name].unwrapProperties();
        }
        if (initCallback) {
            initCallback(channel);
        }
        channel.exec({type: QWebChannelMessageTypes.idle});
    });
};

function QObject(name, data, webChannel) {
    this.__id__ = name;
    webChannel.objects[name] = this;

    var object = this;
    this.__objectSignals__ = {};
    this.__propertyCache__ = {};

    var unwrapQObject = function(response) {
        if (response instanceof Array) {
            return response.map(unwrapQObject);
        }
        if (!(response instanceof Object)) {
            return response;
        }
        if (!response["__QObject*__"]) {
            return response;
        }
        var objectId = response["__object__"];
        if (webChannel.objects[objectId]) {
            return webChannel.objects[objectId];
        }
        return new QObject(objectId, response["data"], webChannel);
    };

    this.unwrapProperties = function() {
        for (var propertyIdx in data.properties) {
            object[data.properties[propertyIdx][0]] = unwrapQObject(object[data.properties[propertyIdx][0]]);
        }
    };

    this.propertyUpdate = function(signals, propertyMap) {
        for (var propertyIndex in propertyMap) {
            var propertyValue = unwrapQObject(propertyMap[propertyIndex]);
            object[data.properties[propertyIndex][0]] = propertyValue;
        }
        for (var signalName in signals) {
            object.signalEmitted(signalName, signals[signalName]);
        }
    };

    this.signalEmitted = function(signalName, signalArgs) {
        var callbacks = object.__objectSignals__[signalName];
        if (callbacks) {
            callbacks.forEach(function(callback) {
                callback.apply(callback, signalArgs);
            });
        }
    };

    function addSignal(signalData, isProperty) {
        var signalName = signalData[0];
        var signalIndex = signalData[1];
        object[signalName] = {
            connect: function(callback) {
                if (typeof callback !== "function") {
                    console.error("Bad callback given to connect to signal " + signalName);
                    return;
                }
                object.__objectSignals__[signalIndex] = object.__objectSignals__[signalIndex] || [];
                object.__objectSignals__[signalIndex].push(callback);
                if (!isProperty && object.__objectSignals__[signalIndex].length === 1) {
                    webChannel.exec({
                        type: QWebChannelMessageTypes.connectToSignal,
                        object: object.__id__,
                        signal: signalIndex
                    });
                }
            },
            disconnect: function(callback) {
                if (typeof callback !== "function") {
                    console.error("Bad callback given to disconnect from signal " + signalName);
                    return;
                }
                var idx = object.__objectSignals__[signalIndex].indexOf(callback);
                if (idx === -1) {
                    console.error("Cannot find such a callback to disconnect from signal " + signalName);
                    return;
                }
                object.__objectSignals__[signalIndex].splice(idx, 1);
                if (!isProperty && object.__objectSignals__[signalIndex].length === 0) {
                    webChannel.exec({
                        type: QWebChannelMessageTypes.disconnectFromSignal,
                        object: object.__id__,
                        signal: signalIndex
                    });
                }
            }
        };
    }

    function addMethod(methodData) {
        var methodName = methodData[0];
        var methodIdx = methodData[1];
        object[methodName] = function() {
            var args = [];
            var callback;
            for (var i = 0; i < arguments.length; ++i) {
                var arg = arguments[i];
                if (typeof arg === "function")
                    callback = arg;
                else
                    args.push(arg);
            }
            webChannel.exec({
                type: QWebChannelMessageTypes.invokeMethod,
                object: object.__id__,
                method: methodIdx,
                args: args
            }, function(response) {
                if (response !== undefined) {
                    var result = unwrapQObject(response);
                    if (callback) {
                        callback(result);
                    }
                }
            });
        };
    }

    data.methods.forEach(addMethod);
    data.properties.forEach(function(propertyData) {
        object[propertyData[0]] = unwrapQObject(propertyData[1]);
    });
    data.signals.forEach(function(signalData) {
        addSignal(signalData, false);
    });
}
